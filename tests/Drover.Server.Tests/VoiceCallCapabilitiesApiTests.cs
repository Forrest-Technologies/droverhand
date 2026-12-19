namespace Drover.Server.Tests;

/// <summary>
/// The member-readable call capabilities of a conversation: one boolean, the same conversation authorization as a
/// call, and no provider request.
/// </summary>
public sealed class VoiceCallCapabilitiesApiTests(PostgresServer postgres) : VoiceTestBase(postgres)
{
    #region Private Fields

    private readonly string avatarKey = Guid.NewGuid().ToString("N");

    private readonly FaceCatalog avatarProvider = new();

    private readonly TalkingAvatarAccount account = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        base.ConfigureServices(services);
        services.AddHttpClient(SimliProvider.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => avatarProvider);
        services.AddHttpClient(TalkingAvatarProvider.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => account);
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_member_reads_video_available_for_their_conversation_and_never_sees_provider_settings()
    {
        var alice = await SeedPerson("capability-owner");
        var bob = await SeedMember(alice.SpaceId, "capability-member", MembershipRole.Member);
        var owner = await SignIn(alice.Email, alice.Password);
        var member = await SignIn(bob.Email, bob.Password);
        var seeded = await SeedBotWithSpeech(owner, alice.SpaceId, alice.UserId);
        var space = Space(alice.SpaceId);
        var memberThread = await Read<ThreadSummary>(await member.Put($"{space}/bots/{seeded.Bot.Id}/main-thread"));
        (await owner.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        var face = Guid.NewGuid();
        await SetFace(owner, space, seeded.Bot.Id, face.ToString());
        var requestsBefore = avatarProvider.Requests;

        var allowed = await member.Get($"{space}/threads/{memberThread.Id}/call/capabilities");
        var body = await allowed.Content.ReadAsStringAsync(Token);
        var capabilities = JsonSerializer.Deserialize<CallCapabilitiesResponse>(body, Json)!;

        allowed.StatusCode.Should().Be(HttpStatusCode.OK);
        capabilities.VideoAvailable.Should().BeTrue();
        JsonElement.Parse(body).EnumerateObject().Select(property => property.Name)
            .Should().Equal("videoAvailable");
        body.Should().NotContain(avatarKey).And.NotContain(face.ToString());
        (await member.Get($"{space}/voice/simli")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await member.Get($"{space}/voice/talking-avatar")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await member.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey)))
            .StatusCode.Should().Be(HttpStatusCode.Forbidden);
        avatarProvider.Requests.Should().Be(requestsBefore, "capabilities never ask the avatar provider");
        Speech.Calls.Should().BeEmpty("capabilities never open a live call");
        (await member.Get($"{space}/threads/{memberThread.Id}/call")).StatusCode
            .Should().Be(HttpStatusCode.UpgradeRequired, "call-time enforcement is unchanged");
    }

    [Fact]
    public async Task Unauthenticated_cross_space_and_private_thread_reads_are_refused()
    {
        var alice = await SeedPerson("capability-alice");
        var bob = await SeedMember(alice.SpaceId, "capability-bob", MembershipRole.Admin);
        var eve = await SeedPerson("capability-eve");
        var owner = await SignIn(alice.Email, alice.Password);
        var asBob = await SignIn(bob.Email, bob.Password);
        var asEve = await SignIn(eve.Email, eve.Password);
        var seeded = await SeedBotWithSpeech(owner, alice.SpaceId, alice.UserId);
        var path = $"{Space(alice.SpaceId)}/threads/{seeded.Thread.Id}/call/capabilities";

        (await NewClient().Get(path)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await asBob.Get(path)).StatusCode.Should().Be(HttpStatusCode.NotFound, "another member's private conversation is not found");
        (await asEve.Get(path)).StatusCode.Should().Be(HttpStatusCode.NotFound, "Eve is no member of the space");
        (await asEve.Get($"{Space(eve.SpaceId)}/threads/{seeded.Thread.Id}/call/capabilities")).StatusCode
            .Should().Be(HttpStatusCode.NotFound, "the conversation is in another space");
        (await owner.Get($"{Space(alice.SpaceId)}/threads/{Guid.CreateVersion7()}/call/capabilities")).StatusCode
            .Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Video_is_unavailable_without_a_live_face_or_when_live_avatars_are_off()
    {
        var alice = await SeedPerson("capability-policy");
        var owner = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(owner, alice.SpaceId, alice.UserId);
        var space = Space(alice.SpaceId);
        var path = $"{space}/threads/{seeded.Thread.Id}/call/capabilities";

        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeFalse("the bot has no live face");

        (await owner.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        await SetFace(owner, space, seeded.Bot.Id, Guid.NewGuid().ToString());
        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeTrue();

        await SetFace(owner, space, seeded.Bot.Id, string.Empty);
        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeFalse("the live face was cleared");

        await SetFace(owner, space, seeded.Bot.Id, Guid.NewGuid().ToString());
        (await owner.Delete($"{space}/voice/simli/key")).EnsureSuccessStatusCode();
        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeFalse("the matching provider is not connected");

        (await owner.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        var disabled = new Dictionary<string, string?>(Settings)
        {
            ["Drover:Policy:Rules:AllowLiveAvatars"] = "false",
        };
        await using var peer = NewPeerServer(disabled);
        var onPeer = await SignIn(peer, alice.Email, alice.Password);
        (await Read<CallCapabilitiesResponse>(await onPeer.Get(path))).VideoAvailable.Should().BeFalse();
        (await onPeer.Put($"{space}/voice/simli/key", new SetSimliKeyRequest(avatarKey)))
            .StatusCode.Should().Be(HttpStatusCode.BadRequest, "connecting a live avatar stays refused while the rule is off");
        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeTrue("the original server still allows live avatars");
    }

    [Fact]
    public async Task Talking_Avatar_is_available_only_when_that_provider_is_connected()
    {
        var alice = await SeedPerson("capability-talking");
        var owner = await SignIn(alice.Email, alice.Password);
        var seeded = await SeedBotWithSpeech(owner, alice.SpaceId, alice.UserId);
        var space = Space(alice.SpaceId);
        var path = $"{space}/threads/{seeded.Thread.Id}/call/capabilities";
        account.Accepted = avatarKey;
        (await owner.Put($"{space}/voice/talking-avatar/key", new SetTalkingAvatarKeyRequest(avatarKey))).EnsureSuccessStatusCode();
        (await owner.Put($"{space}/bots/{seeded.Bot.Id}/definition", new { TalkingAvatarId = "ava4" })).EnsureSuccessStatusCode();

        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeTrue();
        (await owner.Delete($"{space}/voice/talking-avatar/key")).EnsureSuccessStatusCode();
        (await Read<CallCapabilitiesResponse>(await owner.Get(path))).VideoAvailable.Should().BeFalse();
        avatarProvider.Requests.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private async Task<ApiClient> SignIn(DroverFactory peer, string email, string password)
    {
        var client = NewClient(peer);
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<BotDetail> SetFace(ApiClient client, string space, Guid botId, string? faceId) =>
        await Read<BotDetail>(await client.Put($"{space}/bots/{botId}/definition", new { SimliFaceId = faceId }));

    #endregion

    #region Nested Types

    private sealed class FaceCatalog : HttpMessageHandler
    {
        #region Properties

        public int Requests { get; private set; }

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Requests++;
            if (request.Method == HttpMethod.Get && request.RequestUri?.AbsolutePath == "/faces")
            {
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = JsonContent.Create(new[] { new SimliFace(Guid.NewGuid(), "Sample face") }),
                });
            }

            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Unauthorized));
        }

        #endregion
    }

    private sealed class TalkingAvatarAccount : HttpMessageHandler
    {
        #region Properties

        public string? Accepted { get; set; }

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var auth = request.Headers.Authorization;
            return Task.FromResult(request.Method == HttpMethod.Get && auth?.Scheme == "Bearer"
                && auth.Parameter == Accepted
                ? new HttpResponseMessage(HttpStatusCode.OK)
                : new HttpResponseMessage(HttpStatusCode.Unauthorized));
        }

        #endregion
    }

    #endregion
}
