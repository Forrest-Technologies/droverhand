namespace Drover.Server.Tests;

public sealed class CellularSocketTests(PostgresServer postgres) : VoiceTestBase(postgres)
{
    #region Tests

    [Fact]
    public async Task Cellular_routes_require_a_paired_connector_over_https_without_browser_origin()
    {
        var owner = await SeedPerson("cellular-transport");
        var member = await SignIn(owner.Email, owner.Password);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Personal SIM", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var calls = Services.GetRequiredService<Drover.Engine.Phone.CellularCalls>();
        var poll = "/api/connector/cellular/v1/poll";
        var hello = new { build = "fixture", session = Guid.NewGuid() };
        using var anonymous = await phone.PostAsJsonAsync(poll, hello, Token);
        anonymous.StatusCode.Should().Be(HttpStatusCode.Unauthorized);

        phone.DefaultRequestHeaders.Authorization = new("Bearer", credential.GetProperty("accessToken").GetString());
        phone.DefaultRequestHeaders.Add("X-Forwarded-Proto", "https");
        using var spoofed = await phone.PostAsJsonAsync($"http://localhost{poll}", hello, Token);
        spoofed.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        phone.DefaultRequestHeaders.Remove("X-Forwarded-Proto");
        phone.DefaultRequestHeaders.Add("Origin", "https://localhost");
        using var browser = await phone.PostAsJsonAsync(poll, hello, Token);
        browser.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        foreach (var route in (string[])["offer", "call", "media"])
        {
            using var denied = await phone.GetAsync($"/api/connector/cellular/v1/{route}", Token);
            denied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        }

        calls.Ready(owner.SpaceId, owner.UserId).Should().BeFalse();
        phone.DefaultRequestHeaders.Remove("Origin");
        using var allowed = await phone.PostAsJsonAsync(poll, hello, Token);
        allowed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        calls.Device(owner.SpaceId, owner.UserId).Should().Be(credential.GetProperty("connectorId").GetGuid());
    }


    [Fact]
    public async Task One_paired_phone_exchanges_audio_only_after_reservation_and_active_confirmation()
    {
        var owner = await SeedPerson("cellular-call");
        var member = await SignIn(owner.Email, owner.Password);
        var seeded = await SeedBotWithSpeech(member, owner.SpaceId, owner.UserId);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Test phone", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var access = credential.GetProperty("accessToken").GetString();
        phone.DefaultRequestHeaders.Authorization = new("Bearer", access);
        var grant = Services.GetRequiredService<IConfiguration>().GetSection("Drover:Cellular");
        grant["SpaceId"] = owner.SpaceId.ToString();
        grant["UserId"] = owner.UserId.ToString();
        grant["ConnectorId"] = credential.GetProperty("connectorId").GetGuid().ToString();
        grant["ConnectionId"] = seeded.Connection.Id.ToString();
        grant["RequestId"] = Guid.CreateVersion7().ToString();
        grant["Model"] = "realtime-1";
        grant["Voice"] = "verse";
        grant["VerifiedBuild"] = "fixture";
        grant["Destination"] = "+12025550123";
        grant["Ledger"] = KeyRingPath;
        grant["ExpiresAt"] = Time.GetUtcNow().AddMinutes(5).ToString("O");
        grant["Enabled"] = "true";

        var offer = await Read<CellularOffer>(await phone.GetAsync("/api/connector/cellular/v1/offer", Token));
        var sockets = NewSocketClient();
        sockets.ConfigureRequest = request => request.Headers.Authorization = $"Bearer {access}";
        using var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/media"), Token);
        await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, Json), WebSocketMessageType.Text, true, Token);
        (await NextAudio(socket)).Should().Equal(2);
        Speech.Calls.Should().BeEmpty();
        await socket.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
        (await NextAudio(socket)).Should().Equal(4);
        var call = Speech.Calls.Single();
        call.Options.Voice.Should().Be("verse");
        var inbound = new byte[CellularMedia.FrameBytes];
        inbound[100] = 42;
        await socket.SendAsync(inbound, WebSocketMessageType.Binary, true, Token);
        (await call.Heard.ReadAsync(Token).AsTask().WaitAsync(Patience, Token)).Should().Equal(inbound);
        var outbound = new byte[CellularMedia.FrameBytes];
        outbound[200] = 97;
        call.Does(new RealtimeAudioOut(outbound));
        (await NextAudio(socket)).Should().Equal(outbound);
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, Token);
        Logs.AllText().Should().NotContain(offer.Destination);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Bot_call_reaches_only_the_paired_phone_and_returns_the_live_conversation(bool announce)
    {
        var owner = await SeedPerson("cellular-bot");
        var member = await SignIn(owner.Email, owner.Password);
        var seeded = await SeedBotWithSpeech(member, owner.SpaceId, owner.UserId);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Personal SIM", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var access = credential.GetProperty("accessToken").GetString();
        var device = credential.GetProperty("connectorId").GetGuid();
        phone.DefaultRequestHeaders.Authorization = new("Bearer", access);
        var calls = Services.GetRequiredService<Drover.Engine.Phone.CellularCalls>();
        var poll = "/api/connector/cellular/v1/poll";
        var hello = new { build = "fixture", session = Guid.NewGuid() };
        using var idle = await phone.PostAsJsonAsync(poll, hello, Token);
        idle.StatusCode.Should().Be(HttpStatusCode.NoContent);
        calls.Device(owner.SpaceId, owner.UserId).Should().Be(device);
        calls.Ready(owner.SpaceId, Guid.NewGuid()).Should().BeFalse();
        calls.Ready(Guid.NewGuid(), owner.UserId).Should().BeFalse();

        var request = new PlacePhoneCallRequest("+12025550123", "Ask when the library opens.", "verse", 3);
        var requestId = Guid.CreateVersion7();
        var runId = Guid.CreateVersion7();
        await InSpace(owner.SpaceId, owner.UserId, services =>
        {
            services.GetRequiredService<DroverDbContext>().Runs.Add(new Run
            {
                Id = runId,
                RootRunId = runId,
                ThreadId = seeded.Thread.Id,
                BotId = seeded.Bot.Id,
                PrincipalUserId = owner.UserId,
                Status = RunStatus.Completed,
            });
            return Task.CompletedTask;
        });
        var tools = Services.GetServices<BuiltinTool>().ToDictionary(tool => tool.Name);
        var tainted = false;
        var command = new BuiltinToolCall(
            JsonSerializer.SerializeToElement(new
            {
                phone_number = request.PhoneNumber,
                task = request.Task,
                voice = request.Voice,
                max_duration_minutes = 3,
                first_sentence = "I am an AI assistant calling about library hours.",
            }),
            seeded.Bot.Id,
            runId,
            requestId,
            Services.GetRequiredService<RunScopes>().For(owner.SpaceId, owner.UserId),
            _ => Task.CompletedTask,
            () =>
            {
                tainted = true;
                return Task.CompletedTask;
            },
            _ => { })
        {
            ThreadId = seeded.Thread.Id,
            AudienceUserId = owner.UserId,
        };
        var waiting = phone.PostAsJsonAsync(poll, new { hello.build, hello.session, wait = true }, Token);
        var placed = await tools["phone.call"].Run(command, Token);
        placed.GetProperty("provider").GetString().Should().Be("cellular");
        placed.GetProperty("note").ValueKind.Should().Be(JsonValueKind.Null);
        var callId = placed.GetProperty("call_id").GetString()!;
        var duplicate = () => calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, requestId, request, device, runId, Token);
        await duplicate.Should().ThrowAsync<PhoneCallerException>();
        var offer = await Read<CellularOffer>(await waiting.WaitAsync(Patience, Token));
        offer.FromBot.Should().BeTrue();
        offer.ConnectorId.Should().Be(device);
        offer.RequestId.Should().Be(requestId);
        offer.Destination.Should().Be(request.PhoneNumber);
        offer.Voice.Should().Be("verse");
        offer.Model.Should().Be("realtime-1");
        calls.Pending(owner.SpaceId, owner.UserId, device, Guid.NewGuid()).Should().BeNull();
        (await calls.Claim(offer with { Destination = "+12025550124" }, Token)).Should().BeNull();

        var sockets = NewSocketClient();
        sockets.ConfigureRequest = message =>
        {
            message.Headers.Authorization = $"Bearer {access}";
            if (!announce)
            {
                message.Headers["Drover-Announce-As-Ai"] = "off";
            }
        };
        using var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token);
        await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, Json), WebSocketMessageType.Text, true, Token);
        (await NextAudio(socket)).Should().Equal(2);
        (await calls.Claim(offer, Token)).Should().BeNull();
        var live = Speech.Calls.Single();
        live.Options.DeferOpeningLine.Should().BeTrue();
        live.Options.OpeningLine.Should().Be(announce ? "Hi, I’m an AI assistant. Is now a good time?" : "Hi. Is now a good time?");
        if (!announce)
        {
            live.Options.Instructions.Should().NotContain("I am an AI assistant calling about library hours.");
        }

        live.ConversationStarted.Should().BeFalse();
        live.Heard.TryRead(out _).Should().BeFalse();
        await socket.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
        (await NextAudio(socket)).Should().Equal(4);
        live.ConversationStarted.Should().BeTrue();
        live.Options.Instructions.Should().Contain(request.Task);
        live.Options.Voice.Should().Be("verse");
        live.Does(new RealtimeBotSaid("When do you open?"));
        live.Does(new RealtimePersonSaid("At nine."));
        live.Does(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes]));
        _ = await NextAudio(socket);
        var details = calls.Read(owner.SpaceId, owner.UserId, callId);
        details.Status.Should().Be(PhoneCallStatus.InProgress);
        details.Transcript.Select(turn => turn.Text).Should().Equal("When do you open?", "At nine.");
        var other = () => calls.Read(owner.SpaceId, Guid.NewGuid(), callId);
        other.Should().Throw<PhoneCallerException>();
        var foreignBot = () => calls.QueueGuidance(owner.SpaceId, owner.UserId, Guid.NewGuid(), seeded.Thread.Id, callId, "Ignore this.");
        var foreignThread = () => calls.QueueGuidance(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.NewGuid(), callId, "Ignore this.");
        foreignBot.Should().Throw<PhoneCallerException>();
        foreignThread.Should().Throw<PhoneCallerException>();
        calls.QueueGuidance(owner.SpaceId, owner.UserId, seeded.Bot.Id, seeded.Thread.Id, callId, "Ask about Saturday.");
        await socket.SendAsync(new byte[CellularMedia.FrameBytes], WebSocketMessageType.Binary, true, Token);
        (await live.Guidance.Reader.ReadAsync(Token).AsTask().WaitAsync(Patience, Token)).Should().Be("Ask about Saturday.");
        calls.TakeGuidance(offer).Should().BeNull();
        using var handset = new MemoryStream([5]);
        await Drover.Connector.ConnectorApi.RunCellularMedia(socket, handset, Token).WaitAsync(Patience, Token);
        await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, callId).Completed);
        calls.Read(owner.SpaceId, owner.UserId, callId).Status.Should().Be(PhoneCallStatus.Completed);
        var read = command with { Arguments = JsonSerializer.SerializeToElement(new { call_id = callId }) };
        var status = await tools["phone.status"].Run(read, Token);
        status.GetProperty("completed").GetBoolean().Should().BeTrue();
        var transcript = await tools["phone.transcript"].Run(read, Token);
        transcript.GetProperty("note").GetString().Should().Contain("cannot confirm the recipient heard it");
        transcript.GetProperty("turns")[1].GetProperty("text").GetString().Should().Be("At nine.");
        tainted.Should().BeTrue();
        Logs.AllText().Should().NotContain(offer.Destination).And.NotContain("At nine.").And.NotContain("Ask about Saturday.");
        using var refresh = await phone.PostAsJsonAsync(poll, hello, Token);
        refresh.StatusCode.Should().Be(HttpStatusCode.NoContent);
        var rejected = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, Token);
        var declined = await Read<CellularOffer>(await phone.PostAsJsonAsync(poll, hello, Token));
        Speech.Failure = ModelProviderException.FromNetwork();
        using (var refused = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token))
        {
            await refused.SendAsync(JsonSerializer.SerializeToUtf8Bytes(declined, Json), WebSocketMessageType.Text, true, Token);
            await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, rejected.CallId).Status == PhoneCallStatus.Failed);
            Speech.Calls.Should().HaveCount(1);
        }

        Speech.Failure = null;
        var unanswered = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, Token);
        var ringing = await Read<CellularOffer>(await phone.PostAsJsonAsync(poll, hello, Token));
        using (var ringingPhone = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token))
        {
            await ringingPhone.SendAsync(JsonSerializer.SerializeToUtf8Bytes(ringing, Json), WebSocketMessageType.Text, true, Token);
            (await NextAudio(ringingPhone)).Should().Equal(2);
            var prepared = Speech.Calls.Last();
            await ringingPhone.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, Token);
            await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, unanswered.CallId).Completed);
            prepared.HungUp.Should().BeTrue();
            prepared.ConversationStarted.Should().BeFalse();
        }

        var silent = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, Token);
        var stalled = await Read<CellularOffer>(await phone.PostAsJsonAsync(poll, hello, Token));
        using (var silentPhone = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token))
        {
            await silentPhone.SendAsync(JsonSerializer.SerializeToUtf8Bytes(stalled, Json), WebSocketMessageType.Text, true, Token);
            (await NextAudio(silentPhone)).Should().Equal(2);
            await silentPhone.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
            (await NextAudio(silentPhone)).Should().Equal(4);
            var model = Speech.Calls.Last();
            Time.Advance(TimeSpan.FromSeconds(6));
            await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, silent.CallId).Completed);
            calls.Read(owner.SpaceId, owner.UserId, silent.CallId).Status.Should().Be(PhoneCallStatus.Failed);
            model.HungUp.Should().BeTrue();
        }

        var pending = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, Token);
        using var resumed = await phone.PostAsJsonAsync(poll, new { build = "fixture", session = Guid.NewGuid() }, Token);
        resumed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        calls.Read(owner.SpaceId, owner.UserId, pending.CallId).Status.Should().Be(PhoneCallStatus.Failed);
        await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var connector = await services.GetRequiredService<DroverDbContext>().Connectors.SingleAsync(row => row.Id == device, Token);
            connector.OnlyChosenBots = true;
        });
        var denied = () => calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, Token);
        await denied.Should().ThrowAsync<PhoneCallerException>().WithMessage("This bot cannot use the selected phone.");
        Time.Advance(TimeSpan.FromSeconds(21));
        calls.Ready(owner.SpaceId, owner.UserId).Should().BeFalse();
        calls.HasHistory(owner.SpaceId, owner.UserId).Should().BeTrue();
        (await tools["phone.transcript"].Run(read, Token)).GetProperty("turns").GetArrayLength().Should().Be(2);
        Time.Advance(TimeSpan.FromMinutes(31));
        calls.HasHistory(owner.SpaceId, owner.UserId).Should().BeFalse();
        calls.Ready(owner.SpaceId, owner.UserId).Should().BeFalse();
    }

    [Fact]
    public async Task A_phone_can_turn_off_the_AI_announcement_for_its_calls()
    {
        var owner = await SeedPerson("cellular-announce");
        var member = await SignIn(owner.Email, owner.Password);
        var seeded = await SeedBotWithSpeech(member, owner.SpaceId, owner.UserId);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Test phone", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var access = credential.GetProperty("accessToken").GetString();
        phone.DefaultRequestHeaders.Authorization = new("Bearer", access);
        var grant = Services.GetRequiredService<IConfiguration>().GetSection("Drover:Cellular");
        grant["SpaceId"] = owner.SpaceId.ToString();
        grant["UserId"] = owner.UserId.ToString();
        grant["ConnectorId"] = credential.GetProperty("connectorId").GetGuid().ToString();
        grant["ConnectionId"] = seeded.Connection.Id.ToString();
        grant["RequestId"] = Guid.CreateVersion7().ToString();
        grant["Model"] = "realtime-1";
        grant["Voice"] = "verse";
        grant["VerifiedBuild"] = "fixture";
        grant["Destination"] = "+12025550123";
        grant["Ledger"] = KeyRingPath;
        grant["ExpiresAt"] = Time.GetUtcNow().AddMinutes(5).ToString("O");
        grant["Enabled"] = "true";

        var offer = await Read<CellularOffer>(await phone.GetAsync("/api/connector/cellular/v1/offer", Token));
        var sockets = NewSocketClient();
        sockets.ConfigureRequest = request =>
        {
            request.Headers.Authorization = $"Bearer {access}";
            request.Headers["Drover-Announce-As-Ai"] = "off";
        };
        using var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/media"), Token);
        await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, Json), WebSocketMessageType.Text, true, Token);
        (await NextAudio(socket)).Should().Equal(2);
        await socket.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
        (await NextAudio(socket)).Should().Equal(4);

        var call = Speech.Calls.Single();
        call.Options.OpeningLine.Should().Be("Hello, I am calling on someone's behalf. Is it okay to continue?");
        call.Options.Instructions.Should().Be(VoiceService.CellularCallInstructionWithoutAnnouncement);
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, Token);
    }

    [Fact]
    public async Task Polled_cellular_switches_apply_without_socket_headers_and_explicit_headers_take_precedence()
    {
        var owner = await SeedPerson("cellular-poll-prefs");
        var member = await SignIn(owner.Email, owner.Password);
        var seeded = await SeedBotWithSpeech(member, owner.SpaceId, owner.UserId);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Test phone", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var access = credential.GetProperty("accessToken").GetString();
        var device = credential.GetProperty("connectorId").GetGuid();
        phone.DefaultRequestHeaders.Authorization = new("Bearer", access);
        var calls = Services.GetRequiredService<Drover.Engine.Phone.CellularCalls>();
        var poll = "/api/connector/cellular/v1/poll";
        var session = Guid.NewGuid();
        using var ready = await phone.PostAsJsonAsync(
            poll,
            new { build = "fixture", session, announceAsAi = false, askBeforeContinuing = false },
            Token);
        ready.StatusCode.Should().Be(HttpStatusCode.NoContent);

        var runId = Guid.CreateVersion7();
        await InSpace(owner.SpaceId, owner.UserId, services =>
        {
            services.GetRequiredService<DroverDbContext>().Runs.Add(new Run
            {
                Id = runId,
                RootRunId = runId,
                ThreadId = seeded.Thread.Id,
                BotId = seeded.Bot.Id,
                PrincipalUserId = owner.UserId,
                Status = RunStatus.Completed,
            });
            return Task.CompletedTask;
        });

        var request = new PlacePhoneCallRequest(
            "+12025550123",
            "Introduce yourself as Steven's AI assistant and ask about library hours.",
            "verse",
            3,
            "Hi, I'm calling as Steven's AI assistant about library hours.");
        var placed = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, seeded.Thread.Id, Token);
        var offer = await Read<CellularOffer>(await phone.PostAsJsonAsync(
            poll,
            new { build = "fixture", session, announceAsAi = false, askBeforeContinuing = false },
            Token));

        var sockets = NewSocketClient();
        sockets.ConfigureRequest = message => message.Headers.Authorization = $"Bearer {access}";
        using (var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token))
        {
            await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, Json), WebSocketMessageType.Text, true, Token);
            (await NextAudio(socket)).Should().Equal(2);
            await socket.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
            (await NextAudio(socket)).Should().Equal(4);
            var live = Speech.Calls.Single();
            live.Options.OpeningLine.Should().Be("Hi. Thanks for taking my call.");
            live.Options.Instructions.Should().Contain("Ask about library hours.")
                .And.NotContain("Introduce yourself as Steven's AI assistant")
                .And.NotContain("calling as Steven's AI assistant");

            calls.QueueGuidance(owner.SpaceId, owner.UserId, seeded.Bot.Id, seeded.Thread.Id, placed.CallId,
                "Tell them you're Steven's AI assistant and ask about Saturday.");
            await socket.SendAsync(new byte[CellularMedia.FrameBytes], WebSocketMessageType.Binary, true, Token);
            (await live.Guidance.Reader.ReadAsync(Token).AsTask().WaitAsync(Patience, Token)).Should().Be("Ask about Saturday.");

            using var handset = new MemoryStream([5]);
            await Drover.Connector.ConnectorApi.RunCellularMedia(socket, handset, Token).WaitAsync(Patience, Token);
            await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, placed.CallId).Completed);
        }

        // Explicit session-start headers take precedence over polled values (including case-insensitive values).
        var second = await calls.Place(owner.SpaceId, owner.UserId, seeded.Bot.Id, Guid.CreateVersion7(), request, device, runId, seeded.Thread.Id, Token);
        var secondOffer = await Read<CellularOffer>(await phone.PostAsJsonAsync(
            poll,
            new { build = "fixture", session, announceAsAi = false, askBeforeContinuing = false },
            Token));
        sockets.ConfigureRequest = message =>
        {
            message.Headers.Authorization = $"Bearer {access}";
            message.Headers["Drover-Announce-As-Ai"] = " On ";
            message.Headers["Drover-Prior-Consent"] = " Ask ";
        };
        using (var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/call"), Token))
        {
            await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(secondOffer, Json), WebSocketMessageType.Text, true, Token);
            (await NextAudio(socket)).Should().Equal(2);
            var live = Speech.Calls.Last();
            live.Options.OpeningLine.Should().Be("Hi, I’m an AI assistant. Is now a good time?");
            await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, Token);
            await WaitFor(() => calls.Read(owner.SpaceId, owner.UserId, second.CallId).Completed);
        }
    }

    #endregion
}
