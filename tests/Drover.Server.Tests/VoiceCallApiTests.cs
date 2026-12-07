namespace Drover.Server.Tests;

/// <summary>
/// A live call over the real server's WebSocket with a stand-in speech-to-speech model: what refuses it before the
/// upgrade, the frames in both directions, and the conversation it leaves behind.
/// </summary>
public sealed class VoiceCallApiTests(PostgresServer postgres) : VoiceTestBase(postgres)
{
    #region Private Fields

    private readonly string avatarKey = Guid.NewGuid().ToString("N");

    private readonly RefusingAvatar avatarProvider = new();

    private readonly TalkingAvatarAccount account = new();

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:Policy:Rules:MaxCallMinutes"] = "10",
    };

    protected override void ConfigureServices(IServiceCollection services)
    {
        base.ConfigureServices(services);
        services.AddHttpClient(SimliProvider.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => avatarProvider);
        services.AddHttpClient(TalkingAvatarProvider.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => account);
    }

    #endregion

    #region A Call

    [Theory]
    [InlineData(false, true, false)]
    [InlineData(true, false, false)]
    [InlineData(true, true, true)]
    public async Task Call_instructions_mention_a_live_face_only_when_video_starts_on(
        bool hasLiveFace,
        bool video,
        bool mentionsLiveFace)
    {
        var alice = await SeedPerson("avatar-instructions");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        if (hasLiveFace)
        {
            await SetFace(client, Space(alice.SpaceId), seeded.Bot.Id, Guid.NewGuid().ToString());
        }

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, avatar: video);
        var instructions = Speech.Calls.Single().Options.Instructions;
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        await FramesUntilEnded(socket);

        instructions
            .Contains("The person can see your live face when video is on in this call.", StringComparison.Ordinal)
            .Should().Be(mentionsLiveFace);
    }

    [Fact]
    public async Task A_provider_rejection_leaves_the_call_open_and_voice_plays()
    {
        var alice = await SeedPerson("avatar-caller");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var face = Guid.NewGuid();
        var space = Space(alice.SpaceId);
        (await client.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        await SetFace(client, space, seeded.Bot.Id, face.ToString());
        avatarProvider.ReleaseToken = new(TaskCreationOptions.RunContinuationsAsynchronously);
        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, avatar: true);

        var first = NextFrame(socket);
        await Task.WhenAll(avatarProvider.TokenRequested.Task, avatarProvider.IceRequested.Task)
            .WaitAsync(TimeSpan.FromSeconds(10), Token);
        first.IsCompleted.Should().BeFalse();
        avatarProvider.ReleaseToken.SetResult();
        (await first).Type.Should().Be(VoiceCallMessages.AvatarUnavailable);
        (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.Ready);
        avatarProvider.Key.Should().Be(avatarKey);
        avatarProvider.Path.Should().Be("/compose/token");
        avatarProvider.FaceId.Should().Be(face.ToString());
        Speech.Calls.Single().Does(new RealtimeAudioOut(new byte[] { 1, 2, 3, 4 }));

        (await NextAudio(socket)).Should().Equal(1, 2, 3, 4);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        (await NextFrame(socket)).Reason.Should().Be(VoiceCallEndReasons.HungUp);
        Logs.AllText().Should().NotContain(avatarKey);
    }

    [Fact]
    public async Task A_voice_call_turns_its_video_on_and_off_without_hanging_up()
    {
        var alice = await SeedPerson("video-switcher");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var space = Space(alice.SpaceId);
        (await client.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        await SetFace(client, space, seeded.Bot.Id, Guid.NewGuid().ToString());
        avatarProvider.ReleaseToken = new(TaskCreationOptions.RunContinuationsAsynchronously);
        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, avatar: false);

        // A voice call opens no avatar session and does not wait for one.
        (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.Ready);
        avatarProvider.TokenRequested.Task.IsCompleted.Should().BeFalse();

        // Turned on, the provider is asked for the face; turned off before it answers, the session is closed and
        // the call never hears that the face is unavailable.
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.VideoOn));
        await avatarProvider.TokenRequested.Task.WaitAsync(TimeSpan.FromSeconds(10), Token);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.VideoOff));
        await avatarProvider.Cancelled.Task.WaitAsync(TimeSpan.FromSeconds(10), Token);
        Speech.Calls.Single().Does(new RealtimeAudioOut(new byte[] { 1, 2, 3, 4 }));
        (await NextAudio(socket)).Should().Equal(1, 2, 3, 4);

        // Turned on again, a face the provider refuses is said, and the voice goes on.
        avatarProvider.ReleaseToken = null;
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.VideoOn));
        (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.AvatarUnavailable);
        Speech.Calls.Single().Does(new RealtimeAudioOut(new byte[] { 5, 6 }));
        (await NextAudio(socket)).Should().Equal(5, 6);

        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        (await NextFrame(socket)).Reason.Should().Be(VoiceCallEndReasons.HungUp);
    }

    [Fact]
    public async Task Simli_is_connected_for_one_space_and_each_bot_sends_its_own_saved_face()
    {
        var alice = await SeedPerson("avatar-owner");
        var bob = await SeedMember(alice.SpaceId, "avatar-member", MembershipRole.Member);
        var other = await SeedPerson("avatar-other-space");
        var client = await SignIn(alice.Email, alice.Password);
        var member = await SignIn(bob.Email, bob.Password);
        var outsider = await SignIn(other.Email, other.Password);
        var space = Space(alice.SpaceId);
        var settings = $"{space}/voice/simli";
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var second = await Read<BotSummary>(await client.Post($"{space}/bots",
            new CreateBotRequest("Second helper", "Answer briefly.", seeded.Connection.Id, "plain")));
        var secondThread = await Read<ThreadSummary>(await client.Put($"{space}/bots/{second.Id}/main-thread"));
        var secret = new SetSimliKeyRequest(avatarKey);

        (await member.Put($"{settings}/key", secret)).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        var saved = await client.Put($"{settings}/key", secret);
        (await Read<SimliSettings>(saved)).Connected.Should().BeTrue();
        (await saved.Content.ReadAsStringAsync(Token)).Should().NotContain(avatarKey);
        (await Read<SimliSettings>(await outsider.Get($"{Space(other.SpaceId)}/voice/simli"))).Connected.Should().BeFalse();
        (await Read<List<SimliFace>>(await client.Get($"{settings}/faces"))).Should().Equal(avatarProvider.Offered);
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var row = await services.GetRequiredService<DroverDbContext>().Secrets
                .SingleAsync(item => item.Kind == SecretKind.SimliKey, Token);
            Encoding.UTF8.GetString(row.Ciphertext).Should().NotContain(avatarKey);
        });

        var faceOne = avatarProvider.Offered.Id;
        var faceTwo = Guid.NewGuid();
        (await SetFace(client, space, seeded.Bot.Id, faceOne.ToString())).SimliFaceId.Should().Be(faceOne);
        (await SetFace(client, space, second.Id, faceTwo.ToString())).SimliFaceId.Should().Be(faceTwo);
        (await SetFace(client, space, second.Id, null)).SimliFaceId.Should().Be(faceTwo);
        foreach (var (threadId, faceId) in new[] { (seeded.Thread.Id, faceOne), (secondThread.Id, faceTwo) })
        {
            using var socket = await Call(client, alice.SpaceId, threadId, avatar: true);
            (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.AvatarUnavailable);
            (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.Ready);
            avatarProvider.FaceId.Should().Be(faceId.ToString());
            await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
            (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.Ended);
        }

        (await SetFace(client, space, second.Id, string.Empty)).SimliFaceId.Should().BeNull();
        (await Read<SimliSettings>(await client.Delete($"{settings}/key"))).Connected.Should().BeFalse();
        (await client.Get($"{settings}/faces")).StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    [Fact]
    public async Task Talking_Avatar_has_a_separate_encrypted_key_and_a_per_bot_face()
    {
        var alice = await SeedPerson("talking-avatar-owner");
        var member = await SeedMember(alice.SpaceId, "talking-avatar-member", MembershipRole.Member);
        var other = await SeedPerson("talking-avatar-other");
        var client = await SignIn(alice.Email, alice.Password);
        var regular = await SignIn(member.Email, member.Password);
        var outsider = await SignIn(other.Email, other.Password);
        var space = Space(alice.SpaceId);
        var settings = $"{space}/voice/talking-avatar";
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var edit = $"{space}/bots/{seeded.Bot.Id}/definition";
        var replacement = Guid.NewGuid().ToString("N");

        (await regular.Put($"{settings}/key", new SetTalkingAvatarKeyRequest(avatarKey)))
            .StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await client.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        account.Accepted = avatarKey;
        var saved = await client.Put($"{settings}/key", new SetTalkingAvatarKeyRequest(avatarKey));
        (await Read<LiveAvatarSettings>(saved)).Connected.Should().BeTrue();
        (await saved.Content.ReadAsStringAsync(Token)).Should().NotContain(avatarKey);
        account.Path.Should().Be("/api/talking-avatar/account");
        account.Version.Should().Be("1");
        (await Read<LiveAvatarSettings>(await outsider.Get($"{Space(other.SpaceId)}/voice/talking-avatar")))
            .Connected.Should().BeFalse();

        var rejected = await client.Put($"{settings}/key", new SetTalkingAvatarKeyRequest(replacement));
        rejected.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await rejected.Content.ReadAsStringAsync(Token)).Should().NotContain(replacement);
        account.Accepted = replacement;
        (await client.Put($"{settings}/key", new SetTalkingAvatarKeyRequest(replacement))).EnsureSuccessStatusCode();
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var row = await services.GetRequiredService<DroverDbContext>().Secrets
                .SingleAsync(item => item.Kind == SecretKind.TalkingAvatarKey, Token);
            Encoding.UTF8.GetString(row.Ciphertext).Should().NotContain(replacement);
        });

        var face = Guid.NewGuid();
        (await SetFace(client, space, seeded.Bot.Id, face.ToString())).SimliFaceId.Should().Be(face);
        var changed = await Read<BotDetail>(await client.Put(edit, new { TalkingAvatarId = " ava4 " }));
        changed.TalkingAvatarId.Should().Be("ava4");
        changed.SimliFaceId.Should().BeNull();
        (await client.Put(edit, new { TalkingAvatarId = "invalid id" })).StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await SetFace(client, space, seeded.Bot.Id, null)).TalkingAvatarId.Should().Be("ava4");
        (await SetFace(client, space, seeded.Bot.Id, face.ToString())).TalkingAvatarId.Should().BeNull();
        (await Read<BotDetail>(await client.Put(edit, new { TalkingAvatarId = "ava7" }))).TalkingAvatarId.Should().Be("ava7");

        (await Read<LiveAvatarSettings>(await client.Delete($"{settings}/key"))).Connected.Should().BeFalse();
        (await Read<SimliSettings>(await client.Get($"{space}/voice/simli"))).Connected.Should().BeTrue();
        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, avatar: true);
        (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.AvatarUnavailable);
        (await NextFrame(socket)).Type.Should().Be(VoiceCallMessages.Ready);
        Speech.Calls.Single().Does(new RealtimeAudioOut(new byte[] { 1, 2, 3, 4 }));
        (await NextAudio(socket)).Should().Equal(1, 2, 3, 4);
        Logs.AllText().Should().NotContain(avatarKey).And.NotContain(replacement);
    }

    private static async Task<BotDetail> SetFace(ApiClient client, string space, Guid botId, string? faceId) =>
        await Read<BotDetail>(await client.Put($"{space}/bots/{botId}/definition", new { SimliFaceId = faceId }));

    [Fact]
    public async Task A_live_sample_uses_the_selected_voice_without_opening_a_conversation()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var connection = await CreateConnection(client, alice.SpaceId);
        await SeedModels(alice.SpaceId, alice.UserId, connection.Id, ("preview", new ModelCapabilities { RealtimeVoice = true }));
        var path = $"{Space(alice.SpaceId)}/voice";
        var settings = new VoiceSettingsRequest(null, null, new VoiceChoiceBody(connection.Id, "preview", "sage"));
        (await client.Put($"{path}/settings", settings)).EnsureSuccessStatusCode();

        var pending = client.Post($"{path}/live-sample");
        await WaitFor(() => !Speech.Calls.IsEmpty);
        var call = Speech.Calls.Single();
        call.Does(new RealtimeAudioOut(new byte[] { 1, 2, 3, 4 }), new RealtimeBotSaid("Voice sample."));

        using var response = await pending.WaitAsync(Patience, Token);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        response.Content.Headers.ContentType!.MediaType.Should().Be("audio/pcm");
        response.Headers.CacheControl!.NoStore.Should().BeTrue();
        (await response.Content.ReadAsByteArrayAsync(Token)).Should().Equal(1, 2, 3, 4);
        call.Options.Model.Should().Be("preview");
        call.Options.Voice.Should().Be("sage");
        call.Options.SampleText.Should().Be("This is a sample of this voice.");
        call.Options.History.Should().BeEmpty();
        call.HungUp.Should().BeTrue();
        Speech.Spoken.Should().BeEmpty();
    }

    [Fact]
    public async Task A_live_sample_can_try_a_live_model_and_voice_before_it_is_chosen()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var connection = await CreateConnection(client, alice.SpaceId);
        await SeedModels(
            alice.SpaceId,
            alice.UserId,
            connection.Id,
            ("preview", new ModelCapabilities { RealtimeVoice = true }),
            ("other", new ModelCapabilities { RealtimeVoice = true }),
            ("speaker", new ModelCapabilities { TextToSpeech = true }));
        var path = $"{Space(alice.SpaceId)}/voice";
        (await client.Put($"{path}/settings", new VoiceSettingsRequest(null, null, new VoiceChoiceBody(connection.Id, "preview", "sage")))).EnsureSuccessStatusCode();

        var refused = await client.Post($"{path}/live-sample", new LiveSampleRequest(connection.Id, "speaker"));
        var pending = client.Post($"{path}/live-sample", new LiveSampleRequest(connection.Id, "other", "ash"));
        await WaitFor(() => !Speech.Calls.IsEmpty);
        var call = Speech.Calls.Single();
        call.Does(new RealtimeAudioOut(new byte[] { 1, 2 }), new RealtimeBotSaid("Voice sample."));

        using var response = await pending.WaitAsync(Patience, Token);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, "speaker is not marked as holding live calls");
        call.Options.Model.Should().Be("other");
        call.Options.Voice.Should().Be("ash");
    }

    [Fact]
    public async Task A_call_with_a_bot_that_has_its_own_live_voice_uses_it_instead_of_the_spaces()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        await SeedModels(alice.SpaceId, alice.UserId, seeded.Connection.Id, ("realtime-2", new ModelCapabilities { RealtimeVoice = true }));
        var space = new VoiceSettingsRequest(null, null, new VoiceChoiceBody(seeded.Connection.Id, "realtime-1", "sage"));
        (await client.Put($"{Space(alice.SpaceId)}/voice/settings", space)).EnsureSuccessStatusCode();
        var own = new BotVoiceBody(null, new VoiceChoiceBody(seeded.Connection.Id, "realtime-2", "ash"));
        var update = new UpdateBotRequest(null, null, null, null, null, null, null, null, null, null, null, null, null, Voice: own);
        (await client.Put($"{Space(alice.SpaceId)}/bots/{seeded.Bot.Id}/definition", update)).EnsureSuccessStatusCode();

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, origin: "https://localhost");
        await NextFrame(socket);
        var call = Speech.Calls.Single();

        call.Options.Model.Should().Be("realtime-2");
        call.Options.Voice.Should().Be("ash");
    }

    [Fact]
    public async Task A_call_carries_audio_both_ways_and_leaves_its_words_in_the_conversation()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var bot = await services.GetRequiredService<DroverDbContext>().Bots.SingleAsync(bot => bot.Id == seeded.Bot.Id, Token);
            bot.Name = "Weather Desk";
            bot.DescriptionForBots = "Explains local weather.";
        });
        await SeedMessages(
            alice.SpaceId,
            alice.UserId,
            seeded.Thread.Id,
            new Message { Role = MessageRole.User, AuthorUserId = alice.UserId, Parts = [new TextPart("Earlier question.")], CreatedAt = Time.GetUtcNow() },
            new Message { Role = MessageRole.Assistant, AuthorBotId = seeded.Bot.Id, Parts = [new ReasoningPart("hidden"), new TextPart("Earlier answer.")], CreatedAt = Time.GetUtcNow() });

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id, origin: "https://localhost");
        var ready = await NextFrame(socket);
        var call = Speech.Calls.Single();
        await socket.SendAsync(new byte[] { 1, 2, 3, 4 }, WebSocketMessageType.Binary, true, Token);
        var heard = await call.Heard.ReadAsync(Token).AsTask().WaitAsync(Patience, Token);
        call.Does(
            new RealtimePersonStartedSpeaking(),
            new RealtimePersonSaid("What is the weather?"),
            new RealtimeAudioOut(new byte[] { 9, 8, 7 }),
            new RealtimeBotSaying("Sunny"),
            new RealtimeBotSaid("Sunny all day."),
            new RealtimeTurnUsage(12, 34));
        var started = await NextFrame(socket);
        var personSaid = await NextFrame(socket);
        var audio = await NextAudio(socket);
        var saying = await NextFrame(socket);
        var botSaid = await NextFrame(socket);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Interrupt) { HeardMs = 250 });
        var interrupted = await call.Interrupts.ReadAsync(Token).AsTask().WaitAsync(Patience, Token);
        call.Does(new RealtimePersonSaid("Thanks, bye."));
        var trailing = await NextFrame(socket);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        var ended = await NextFrame(socket);
        var messages = await Read<List<MessageResponse>>(await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/messages"));
        var thread = await Read<ThreadSummary>(await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}"));

        ready.Should().Be(new VoiceCallFrame(VoiceCallMessages.Ready) { Model = "realtime-1", Voice = "alloy", MaxMinutes = 10 });
        (call.Address, call.Key).Should().Be((new Uri("https://speech.example.test/v1"), "sk-test-speech-key"));
        call.Options.Instructions.Should().StartWith("You are Weather Desk, the bot this person called.")
            .And.Contain("Use Weather Desk when asked who you are.")
            .And.Contain("Explains local weather.")
            .And.Contain("Answer briefly.")
            .And.EndWith(VoiceService.SpokenReplyInstruction);
        call.Options.History.Should().Equal(new RealtimeTurn(false, "Earlier question."), new RealtimeTurn(true, "Earlier answer."));
        call.Options.TranscriptionModel.Should().Be("whisper-1");
        heard.Should().Equal(1, 2, 3, 4);
        started.Type.Should().Be(VoiceCallMessages.PersonStarted);
        (personSaid.Type, personSaid.Text).Should().Be((VoiceCallMessages.PersonSaid, "What is the weather?"));
        audio.Should().Equal(9, 8, 7);
        (saying.Type, saying.Text).Should().Be((VoiceCallMessages.BotSaying, "Sunny"));
        (botSaid.Type, botSaid.Text).Should().Be((VoiceCallMessages.BotSaid, "Sunny all day."));
        interrupted.Should().Be(250);
        trailing.Text.Should().Be("Thanks, bye.");
        (ended.Type, ended.Reason).Should().Be((VoiceCallMessages.Ended, VoiceCallEndReasons.HungUp));
        messages.Select(message => (message.Role, message.Parts.Single(part => part.Kind == "text").Text)).Should().Equal(
            ("user", "Earlier question."),
            ("assistant", "Earlier answer."),
            ("user", "What is the weather?"),
            ("assistant", "Sunny all day."),
            ("user", "Thanks, bye."));
        messages[3].Should().Match<MessageResponse>(reply => reply.RunId == null && reply.Model == "realtime-1");
        thread.ActiveRunId.Should().BeNull("a call starts no run");
        await WaitFor(() => call.HungUp);
        Logs.AllText().Should().NotContainAny("What is the weather?", "Sunny all day.", "sk-test-speech-key");
    }

    [Fact]
    public async Task Withheld_messages_do_not_crowd_out_the_conversation_the_call_can_read()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var withheld = Enumerable.Range(0, VoiceService.CallHistoryMessages).Select(_ => new Message
        {
            Role = MessageRole.User,
            AuthorUserId = alice.UserId,
            Withheld = true,
            Parts = [new TextPart("Withheld text.")],
            CreatedAt = Time.GetUtcNow(),
        });
        await SeedMessages(alice.SpaceId, alice.UserId, seeded.Thread.Id,
            [
                new Message
                {
                    Role = MessageRole.User,
                    AuthorUserId = alice.UserId,
                    Parts = [new TextPart("Remember my forecast.")],
                    CreatedAt = Time.GetUtcNow(),
                },
                .. withheld,
            ]);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        var options = Speech.Calls.Single().Options;
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        await FramesUntilEnded(socket);
        options.History.Should().Equal(new RealtimeTurn(false, "Remember my forecast."));
        options.Instructions.Should().StartWith("You are Helper, the bot this person called.").And.NotContain("Bot description");
    }

    [Fact]
    public async Task A_reply_whose_words_arrive_late_is_stored_after_them_and_the_provider_ending_the_call_ends_it()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        var call = Speech.Calls.Single();
        call.Does(new RealtimeBotSaid("It is noon."), new RealtimePersonSaid("What time is it?"), new RealtimeBotSaid("Anything else?"));
        call.Ends();
        var frames = await FramesUntilEnded(socket);
        var messages = await Read<List<MessageResponse>>(await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/messages"));

        frames[^1].Reason.Should().Be(VoiceCallEndReasons.Provider);
        messages.Select(message => (message.Role, message.Parts.Single().Text)).Should().Equal(
            ("user", "What time is it?"),
            ("assistant", "It is noon."),
            ("assistant", "Anything else?"));
    }

    [Fact]
    public async Task A_call_ends_at_the_servers_time_limit()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        Time.Advance(TimeSpan.FromMinutes(11));
        var frames = await FramesUntilEnded(socket);

        frames[^1].Reason.Should().Be(VoiceCallEndReasons.TimeLimit);
    }

    [Fact]
    public async Task A_run_that_starts_during_a_call_ends_the_call_instead_of_mixing_the_two()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        await SeedActiveRun(alice.SpaceId, alice.UserId, seeded.Thread.Id, seeded.Bot.Id);
        Speech.Calls.Single().Does(new RealtimePersonSaid("Hello?"), new RealtimeBotSaid("Hi."));
        var frames = await FramesUntilEnded(socket);
        var messages = await Read<List<MessageResponse>>(await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/messages"));

        frames.Should().Contain(frame => frame.Type == VoiceCallMessages.Failed && frame.Message == VoiceCallSession.RunStarted);
        frames[^1].Reason.Should().Be(VoiceCallEndReasons.Server);
        messages.Should().BeEmpty("the run is the conversation's one writer");
    }

    [Fact]
    public async Task A_side_chat_deleted_from_another_screen_ends_its_call()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var side = await Read<ThreadSummary>(await client.Post(
            $"{Space(alice.SpaceId)}/bots/{seeded.Bot.Id}/threads",
            new CreateThreadRequest(null)));

        using var socket = await Call(client, alice.SpaceId, side.Id);
        await NextFrame(socket);
        (await client.Delete($"{Space(alice.SpaceId)}/threads/{side.Id}")).EnsureSuccessStatusCode();
        Speech.Calls.Single().Does(new RealtimePersonSaid("Hello?"), new RealtimeBotSaid("Hi."));
        var frames = await FramesUntilEnded(socket);

        frames.Should().Contain(frame =>
            frame.Type == VoiceCallMessages.Failed && frame.Message == VoiceCallSession.ConversationGone);
        frames[^1].Reason.Should().Be(VoiceCallEndReasons.Server);
    }

    [Fact]
    public async Task The_typed_client_holds_a_call_and_reports_a_refusal_with_the_servers_sentence()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var api = new DroverApi(NewRelay(client)) { AntiforgeryToken = client.Cookie("XSRF-TOKEN") };
        Task<WebSocket> Connect(Uri address, CancellationToken cancellationToken)
        {
            var sockets = NewSocketClient();
            sockets.ConfigureRequest = request => request.Headers.Cookie = client.CookieHeader;
            return sockets.ConnectAsync(address, cancellationToken);
        }

        await using var call = await api.OpenCall(alice.SpaceId, seeded.Thread.Id, Connect, Token);
        await using var events = call.Read(Token).GetAsyncEnumerator(Token);
        async Task<VoiceCallEvent> Next() => await events.MoveNextAsync().AsTask().WaitAsync(Patience, Token) ? events.Current : throw new EndOfStreamException();
        var ready = await Next();
        var model = Speech.Calls.Single();
        await call.SendAudio(new byte[] { 5, 6 }, Token);
        var heard = await model.Heard.ReadAsync(Token).AsTask().WaitAsync(Patience, Token);
        model.Does(new RealtimePersonSaid("Hello."), new RealtimeAudioOut(new byte[] { 7 }), new RealtimeBotSaid("Hi there."));
        var personSaid = await Next();
        var audio = await Next();
        var botSaid = await Next();
        await call.Interrupt(120, Token);
        var interrupted = await model.Interrupts.ReadAsync(Token).AsTask().WaitAsync(Patience, Token);
        await call.HangUp(Token);
        var ended = await Next();
        await SeedActiveRun(alice.SpaceId, alice.UserId, seeded.Thread.Id, seeded.Bot.Id);
        var refused = () => api.OpenCall(alice.SpaceId, seeded.Thread.Id, Connect, Token);

        ready.Should().Be(new VoiceCallReady("realtime-1", "alloy", 10));
        heard.Should().Equal(5, 6);
        personSaid.Should().Be(new VoiceCallPersonSaid("Hello."));
        audio.Should().BeOfType<VoiceCallAudio>().Which.Samples.ToArray().Should().Equal(7);
        botSaid.Should().Be(new VoiceCallBotSaid("Hi there."));
        interrupted.Should().Be(120);
        ended.Should().Be(new VoiceCallEnded(VoiceCallEndReasons.HungUp));
        (await events.MoveNextAsync()).Should().BeFalse("the events end with the call");
        (await refused.Should().ThrowAsync<DroverApiException>()).Which.Should().Match<DroverApiException>(problem =>
            problem.StatusCode == HttpStatusCode.Conflict && problem.Message == VoiceService.BotIsWorking);
        Speech.Calls.Should().ContainSingle("the refused call never reached the provider");
    }

    [Fact]
    public async Task A_direct_call_offers_conversation_show_when_granted_and_posts_the_card_in_the_conversation()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        var call = Speech.Calls.Single();
        var cardToolName = BuiltinTool.ModelName(ConversationCards.ShowName);

        call.Options.Tools.Should().ContainSingle(tool => tool.Name == cardToolName);
        call.Options.Instructions.Should().Contain(ConversationCards.RunGuidance)
            .And.Contain(ConversationCards.VoiceCallGuidance)
            .And.EndWith(VoiceService.SpokenReplyInstruction);

        call.Does(
            new RealtimePersonSaid("Show MSFT stock."),
            new RealtimeToolRequested(
                "call_board_1",
                cardToolName,
                """{"kind":"board","title":"MSFT snapshot","figures":[{"label":"Price","value":"$420.50"}],"states":[],"rows":[]}"""));
        var personSaid = await NextFrame(socket);
        var result = await call.ToolResults.ReadAsync(Token).AsTask().WaitAsync(Patience, Token);
        call.Does(new RealtimeBotSaid("Microsoft is at 420.50. I posted a snapshot card in the conversation."));
        var botSaid = await NextFrame(socket);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        await FramesUntilEnded(socket);
        var messages = await Read<List<MessageResponse>>(await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/messages"));

        personSaid.Text.Should().Be("Show MSFT stock.");
        result.CallId.Should().Be("call_board_1");
        JsonElement.Parse(result.Output).GetProperty("kind").GetString().Should().Be("board");
        JsonElement.Parse(result.Output).GetProperty("fallback").GetString().Should().Contain("MSFT snapshot");
        botSaid.Text.Should().Contain("420.50");
        messages.Should().Contain(message => message.Role == "assistant"
            && message.Parts.Any(part => part.Kind == "tool_call" && part.ToolName == cardToolName));
        messages.Should().Contain(message => message.Role == "tool"
            && message.Parts.Any(part => part.Kind == "tool_result"
                && !part.IsError
                && (part.Result ?? string.Empty).Contains("MSFT snapshot", StringComparison.Ordinal)));
    }

    [Fact]
    public async Task A_direct_call_omits_conversation_show_when_denied()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var cardTool = await db.Tools.SingleAsync(tool => tool.Name == ConversationCards.ShowName, Token);
            await db.ToolGrants
                .Where(grant => grant.BotId == seeded.Bot.Id && grant.ToolId == cardTool.Id)
                .ExecuteUpdateAsync(grant => grant.SetProperty(row => row.Effect, GrantEffect.Deny), Token);
        });

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        var call = Speech.Calls.Single();
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        await FramesUntilEnded(socket);

        call.Options.Tools.Should().BeEmpty();
        call.Options.Instructions.Should().NotContain(ConversationCards.RunGuidance)
            .And.NotContain(ConversationCards.VoiceCallGuidance);
    }

    [Fact]
    public async Task A_provider_error_during_a_call_logs_the_error_code_without_secrets()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);

        using var socket = await Call(client, alice.SpaceId, seeded.Thread.Id);
        await NextFrame(socket);
        var call = Speech.Calls.Single();
        call.Does(new RealtimeFailed(
            ModelFailure.Rejected,
            "The provider refused part of the call (session_limit_reached).",
            "session_limit_reached"));
        var failed = await NextFrame(socket);
        await Send(socket, new VoiceCallFrame(VoiceCallMessages.Hangup));
        await FramesUntilEnded(socket);

        failed.Type.Should().Be(VoiceCallMessages.Failed);
        failed.Message.Should().Be("The provider refused part of the call (session_limit_reached).");
        Logs.AllText().Should().Contain("session_limit_reached")
            .And.NotContain("sk-test-speech-key");
    }

    [Fact]
    public async Task PrepareCall_history_stays_within_the_budget_for_a_long_conversation()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var padding = new string('x', 3_993);
        var messages = Enumerable.Range(1, 20).Select(index => new Message
        {
            Role = index % 2 == 1 ? MessageRole.User : MessageRole.Assistant,
            AuthorUserId = index % 2 == 1 ? alice.UserId : null,
            AuthorBotId = index % 2 == 0 ? seeded.Bot.Id : null,
            Parts = [new TextPart($"msg-{index:D2} {padding}")],
            CreatedAt = Time.GetUtcNow(),
        });
        await SeedMessages(alice.SpaceId, alice.UserId, seeded.Thread.Id, [.. messages]);

        var prepared = await Services.GetRequiredService<VoiceService>()
            .PrepareCall(alice.SpaceId, alice.UserId, seeded.Thread.Id, Token);

        prepared.Problem.Should().BeNull();
        var history = prepared.Value!.Options.History;
        history.Sum(turn => turn.Text.Length).Should().BeLessThanOrEqualTo(8_000);
        history.Should().HaveCount(2);
        history[0].FromBot.Should().BeFalse();
        history[0].Text.Should().StartWith("msg-19 ");
        history[1].FromBot.Should().BeTrue();
        history[1].Text.Should().StartWith("msg-20 ");
    }

    [Fact]
    public async Task PrepareCall_keeps_the_newest_person_message_when_it_alone_fills_the_budget()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        var longPrompt = $"latest-ask {new string('a', 9_000)}";
        await SeedMessages(
            alice.SpaceId,
            alice.UserId,
            seeded.Thread.Id,
            new Message
            {
                Role = MessageRole.User,
                AuthorUserId = alice.UserId,
                Parts = [new TextPart("Earlier question.")],
                CreatedAt = Time.GetUtcNow(),
            },
            new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = seeded.Bot.Id,
                Parts = [new TextPart("Earlier answer.")],
                CreatedAt = Time.GetUtcNow(),
            },
            new Message
            {
                Role = MessageRole.User,
                AuthorUserId = alice.UserId,
                Parts = [new TextPart(longPrompt)],
                CreatedAt = Time.GetUtcNow(),
            });

        var prepared = await Services.GetRequiredService<VoiceService>()
            .PrepareCall(alice.SpaceId, alice.UserId, seeded.Thread.Id, Token);

        prepared.Problem.Should().BeNull();
        var history = prepared.Value!.Options.History;
        history.Should().ContainSingle();
        history[0].FromBot.Should().BeFalse();
        history[0].Text.Should().HaveLength(8_000).And.StartWith("latest-ask ");
    }

    [Fact]
    public async Task PrepareCall_short_conversation_is_sent_whole()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        await SeedMessages(
            alice.SpaceId,
            alice.UserId,
            seeded.Thread.Id,
            new Message
            {
                Role = MessageRole.User,
                AuthorUserId = alice.UserId,
                Parts = [new TextPart("First question.")],
                CreatedAt = Time.GetUtcNow(),
            },
            new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = seeded.Bot.Id,
                Parts = [new TextPart("First answer.")],
                CreatedAt = Time.GetUtcNow(),
            },
            new Message
            {
                Role = MessageRole.User,
                AuthorUserId = alice.UserId,
                Parts = [new TextPart("Follow-up question.")],
                CreatedAt = Time.GetUtcNow(),
            },
            new Message
            {
                Role = MessageRole.Assistant,
                AuthorBotId = seeded.Bot.Id,
                Parts = [new TextPart("Follow-up answer.")],
                CreatedAt = Time.GetUtcNow(),
            });

        var prepared = await Services.GetRequiredService<VoiceService>()
            .PrepareCall(alice.SpaceId, alice.UserId, seeded.Thread.Id, Token);

        prepared.Problem.Should().BeNull();
        prepared.Value!.Options.History.Should().Equal(
            new RealtimeTurn(false, "First question."),
            new RealtimeTurn(true, "First answer."),
            new RealtimeTurn(false, "Follow-up question."),
            new RealtimeTurn(true, "Follow-up answer."));
    }

    #endregion

    #region Refusals

    [Fact]
    public async Task A_call_is_refused_before_the_upgrade_with_a_sentence()
    {
        var alice = await SeedPerson("alice");
        var eve = await SeedPerson("eve");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Admin);
        var client = await SignIn(alice.Email, alice.Password);
        var asBob = await SignIn(bob.Email, bob.Password);
        var asEve = await SignIn(eve.Email, eve.Password);
        var connection = await CreateConnection(client, alice.SpaceId);
        await SeedModels(alice.SpaceId, alice.UserId, connection.Id, ("plain", new ModelCapabilities()));
        var bot = await Read<BotSummary>(await client.Post($"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, "plain")));
        var thread = await Read<ThreadSummary>(await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/main-thread"));
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/call";

        var noModel = await client.Get(path);
        await SeedModels(alice.SpaceId, alice.UserId, connection.Id, ("realtime-1", new ModelCapabilities { RealtimeVoice = true }));
        var unknown = await client.Get($"{Space(alice.SpaceId)}/threads/{Guid.CreateVersion7()}/call");
        var byBob = await asBob.Get(path);
        var byEve = await asEve.Get(path);
        var eveInOwnSpace = await asEve.Get($"{Space(eve.SpaceId)}/threads/{thread.Id}/call");
        var signedOut = await NewClient().Get(path);
        var notASocket = await client.Get(path);
        var badOrigin = await client.Get(path, "Origin", "https://elsewhere.example");
        var badOriginSocket = async () => await Call(client, alice.SpaceId, thread.Id, origin: "https://elsewhere.example");
        await SeedActiveRun(alice.SpaceId, alice.UserId, thread.Id, bot.Id);
        var working = await client.Get(path);

        noModel.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Sentence(noModel)).Should().Be("A live call needs a model that holds live calls. Connect one under Models.");
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        byBob.StatusCode.Should().Be(HttpStatusCode.NotFound, "another member's private conversation is not found, even for an admin");
        byEve.StatusCode.Should().Be(HttpStatusCode.NotFound, "Eve is no member of the space");
        eveInOwnSpace.StatusCode.Should().Be(HttpStatusCode.NotFound, "the conversation is in another space");
        signedOut.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        notASocket.StatusCode.Should().Be(HttpStatusCode.UpgradeRequired, "the call would have been let in, and nothing was opened for a plain request");
        badOrigin.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await Sentence(badOrigin)).Should().Be("A live call can only be opened from DroverHand itself.");
        (await badOriginSocket.Should().ThrowAsync<InvalidOperationException>()).Which.Message.Should().Contain("403");
        working.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Sentence(working)).Should().Be(VoiceService.BotIsWorking);
        Speech.Calls.Should().BeEmpty("no refused request reached the provider");
    }

    [Fact]
    public async Task A_paused_bot_and_a_provider_that_refuses_are_answered_before_the_upgrade()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(client, alice.SpaceId, alice.UserId);
        Speech.Failure = ModelProviderException.FromStatus(401);

        var refused = async () => await Call(client, alice.SpaceId, seeded.Thread.Id);
        (await refused.Should().ThrowAsync<InvalidOperationException>()).Which.Message.Should().Contain("502");

        Speech.Failure = null;
        await InSpace(alice.SpaceId, alice.UserId, async services =>
            (await services.GetRequiredService<DroverDbContext>().Bots.SingleAsync(bot => bot.Id == seeded.Bot.Id, Token)).Status = BotStatus.Paused);
        var paused = await client.Get($"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/call");

        paused.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Sentence(paused)).Should().Be("This bot is paused or removed, so it cannot answer.");
    }

    #endregion

    #region Nested Types

    private sealed class TalkingAvatarAccount : HttpMessageHandler
    {
        #region Properties

        public string? Accepted { get; set; }

        public string? Path { get; private set; }

        public string? Version { get; private set; }

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Path = request.RequestUri?.AbsolutePath;
            Version = request.Headers.GetValues("API-Version").Single();
            var auth = request.Headers.Authorization;
            return Task.FromResult(request.Method == HttpMethod.Get && auth?.Scheme == "Bearer"
                && auth.Parameter == Accepted
                ? new HttpResponseMessage(HttpStatusCode.OK)
                : new HttpResponseMessage(HttpStatusCode.Unauthorized)
                { Content = new StringContent(auth?.Parameter ?? string.Empty) });
        }

        #endregion
    }

    private sealed class RefusingAvatar : HttpMessageHandler
    {
        #region Properties

        public string? Key { get; private set; }

        public string? Path { get; private set; }

        public string? FaceId { get; private set; }

        public SimliFace Offered { get; } = new(Guid.NewGuid(), "Sample face");

        public TaskCompletionSource TokenRequested { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource IceRequested { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource? ReleaseToken { get; set; }

        /// <summary>Set when the call let go of the face while the provider was still answering.</summary>
        public TaskCompletionSource Cancelled { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Overrides

        protected override async Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken)
        {
            if (request.RequestUri?.AbsolutePath == "/compose/ice")
            {
                IceRequested.TrySetResult();
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = JsonContent.Create<object[]>([]) };
            }

            Key = request.Headers.TryGetValues("x-simli-api-key", out var keys) ? keys.Single() : null;
            Path = request.RequestUri?.AbsolutePath;
            if (request.Method == HttpMethod.Get && Path == "/faces")
            {
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = JsonContent.Create(new[] { Offered }) };
            }

            using var payload = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken));
            FaceId = payload.RootElement.GetProperty("faceId").GetString();
            TokenRequested.TrySetResult();
            if (ReleaseToken is { } release)
            {
                try
                {
                    await release.Task.WaitAsync(cancellationToken);
                }
                catch (OperationCanceledException)
                {
                    Cancelled.TrySetResult();
                    throw;
                }
            }

            return new HttpResponseMessage(HttpStatusCode.Unauthorized);
        }

        #endregion
    }

    #endregion

}
