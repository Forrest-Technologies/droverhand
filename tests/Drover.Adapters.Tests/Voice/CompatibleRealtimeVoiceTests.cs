namespace Drover.Adapters.Tests.Voice;

/// <summary>The realtime adapter against a stand-in server on this machine that speaks the realtime protocol.</summary>
public sealed class CompatibleRealtimeVoiceTests : IAsyncLifetime
{
    #region Private Fields

    private readonly ConcurrentQueue<JsonElement> received = new();

    private readonly IHttpClientFactory clients =
        new ServiceCollection().AddHttpClient().BuildServiceProvider().GetRequiredService<IHttpClientFactory>();

    private readonly TaskCompletionSource scriptDone = new(TaskCreationOptions.RunContinuationsAsynchronously);

    private WebApplication? server;

    private Uri address = null!;

    private string? seenAuthorization;

    private string? seenModel;

    private bool refuse;

    // The first audio of the answer: one second of it where a test measures a cut against it.
    private byte[] firstAudio = [5, 6];

    // The stand-in goes on listening once its answer is done, and refuses the cut the way the provider refuses one.
    private bool lingers;

    // The stand-in asks the client to run a tool and waits for its function_call_output + response.create.
    private bool invokesTool;

    private bool deferredOpening;

    private bool refuseConfiguration;

    #endregion

    #region Lifetime

    public async ValueTask InitializeAsync()
    {
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        server = builder.Build();
        server.UseWebSockets();
        server.Map("/v1/realtime", Serve);
        await server.StartAsync(TestContext.Current.CancellationToken);
        address = new Uri($"{server.Urls.First()}/v1");
    }

    public async ValueTask DisposeAsync()
    {
        if (server is not null)
        {
            await server.DisposeAsync();
        }
    }

    #endregion

    #region Tests

    [Fact]
    public async Task Configures_the_call_and_translates_a_whole_turn()
    {
        var key = TestKeys.Generate();
        await using var session = await Open(key, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "You are Atlas. You help plan trips.")
        {
            History = [new RealtimeTurn(false, "Hi"), new RealtimeTurn(true, "Hello Sam.")],
            TranscriptionModel = "gpt-transcribe",
        });

        await session.SendAudio(new byte[] { 1, 0, 2, 0 }, TestContext.Current.CancellationToken);
        List<RealtimeVoiceEvent> events = [];

        await foreach (var read in session.Read(TestContext.Current.CancellationToken))
        {
            events.Add(read);
        }

        seenAuthorization.Should().Be($"Bearer {key}");
        seenModel.Should().Be("gpt-realtime-2.1");
        events.Select(read => read.GetType()).Should().Equal(
            typeof(RealtimePersonStartedSpeaking),
            typeof(RealtimePersonSaid),
            typeof(RealtimeAudioOut),
            typeof(RealtimeBotSaying),
            typeof(RealtimeAudioOut),
            typeof(RealtimeBotSaying),
            typeof(RealtimeBotSaid),
            typeof(RealtimeTurnUsage),
            typeof(RealtimeFailed));
        events.OfType<RealtimePersonSaid>().Single().Text.Should().Be("What is waiting for me?");
        events.OfType<RealtimeAudioOut>().SelectMany(audio => audio.Samples.ToArray()).Should().Equal(5, 6, 7, 8);
        events.OfType<RealtimeBotSaid>().Single().Text.Should().Be("Two things.");
        events.OfType<RealtimeTurnUsage>().Single().Should().Be(new RealtimeTurnUsage(120, 45));
        var failed = events.OfType<RealtimeFailed>().Single();
        failed.Failure.Should().Be(ModelFailure.RetryLater);
        failed.Message.Should().NotContain("PROVIDER-TEXT");

        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        var sent = received.ToArray();
        var setup = sent[0];
        setup.GetProperty("type").GetString().Should().Be("session.update");
        var configured = setup.GetProperty("session");
        configured.GetProperty("type").GetString().Should().Be("realtime");
        configured.GetProperty("instructions").GetString().Should().Be("You are Atlas. You help plan trips.");
        configured.GetProperty("audio").GetProperty("output").GetProperty("voice").GetString().Should().Be("marin");
        configured.GetProperty("audio").GetProperty("input").GetProperty("format").GetProperty("rate").GetInt32().Should().Be(24_000);
        configured.GetProperty("audio").GetProperty("input").GetProperty("transcription").GetProperty("model").GetString().Should().Be("gpt-transcribe");

        // A server that is not the protocol's own is asked only for what every server of the protocol takes.
        configured.GetProperty("audio").GetProperty("input").GetProperty("turn_detection").GetProperty("type").GetString().Should().Be("server_vad");
        configured.GetProperty("audio").GetProperty("input").TryGetProperty("noise_reduction", out _).Should().BeFalse();
        sent[1].GetProperty("item").GetProperty("role").GetString().Should().Be("user");
        sent[2].GetProperty("item").GetProperty("content")[0].GetProperty("type").GetString().Should().Be("output_text");
        sent[2].GetProperty("item").GetProperty("content")[0].GetProperty("text").GetString().Should().Be("Hello Sam.");
        sent[3].GetProperty("type").GetString().Should().Be("input_audio_buffer.append");
        Convert.FromBase64String(sent[3].GetProperty("audio").GetString()!).Should().Equal(1, 0, 2, 0);
    }

    [Fact]
    public async Task Interrupting_an_answer_still_being_made_cancels_it_and_says_how_much_was_heard()
    {
        firstAudio = new byte[RealtimeAudio.SampleRate * RealtimeAudio.BytesPerSample];
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."));
        var reader = session.Read(TestContext.Current.CancellationToken).GetAsyncEnumerator(TestContext.Current.CancellationToken);

        while (await reader.MoveNextAsync() && reader.Current is not RealtimeAudioOut)
        {
        }

        await session.Interrupt(480, TestContext.Current.CancellationToken);
        await session.SendAudio(new byte[] { 3, 0 }, TestContext.Current.CancellationToken);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        await reader.DisposeAsync();

        var sent = received.ToArray();
        sent.Should().ContainSingle(message => message.GetProperty("type").GetString() == "response.cancel");
        var truncate = sent.Single(message => message.GetProperty("type").GetString() == "conversation.item.truncate");
        truncate.GetProperty("item_id").GetString().Should().Be("item_1");
        truncate.GetProperty("audio_end_ms").GetInt32().Should().Be(480);
    }

    [Fact]
    public async Task A_cut_never_reaches_past_the_audio_the_provider_sent()
    {
        firstAudio = new byte[RealtimeAudio.SampleRate * RealtimeAudio.BytesPerSample];
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."));
        var reader = session.Read(TestContext.Current.CancellationToken).GetAsyncEnumerator(TestContext.Current.CancellationToken);

        while (await reader.MoveNextAsync() && reader.Current is not RealtimeAudioOut)
        {
        }

        // The loudspeaker's count runs ahead of the provider's: the provider refuses a cut past what it sent.
        await session.Interrupt(5000, TestContext.Current.CancellationToken);
        await session.Interrupt(5000, TestContext.Current.CancellationToken);
        await session.SendAudio(new byte[] { 3, 0 }, TestContext.Current.CancellationToken);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        await reader.DisposeAsync();

        // One second was sent, so that is the most that can have been heard. The item is cut once.
        var truncate = received.Single(message => message.GetProperty("type").GetString() == "conversation.item.truncate");
        truncate.GetProperty("audio_end_ms").GetInt32().Should().Be(1000);
    }

    [Fact]
    public async Task Interrupting_an_answer_the_provider_already_ended_cancels_nothing_and_its_refusal_is_no_failure()
    {
        lingers = true;
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."));
        await session.SendAudio(new byte[] { 1, 0 }, TestContext.Current.CancellationToken);
        var reader = session.Read(TestContext.Current.CancellationToken).GetAsyncEnumerator(TestContext.Current.CancellationToken);

        // The answer is done, and its last sound is still playing when the person talks over it.
        while (await reader.MoveNextAsync() && reader.Current is not RealtimeTurnUsage)
        {
        }

        await session.Interrupt(0, TestContext.Current.CancellationToken);
        List<RealtimeVoiceEvent> after = [];

        while (await reader.MoveNextAsync())
        {
            after.Add(reader.Current);
        }

        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        received.Should().NotContain(message => message.GetProperty("type").GetString() == "response.cancel");
        received.Should().ContainSingle(message => message.GetProperty("type").GetString() == "conversation.item.truncate");
        after.Should().BeEmpty("the provider's answer to an interruption that came too late is not a failure of the call");
    }

    [Fact]
    public async Task The_service_the_protocol_comes_from_is_asked_for_turns_by_meaning_and_a_cleaned_microphone()
    {
        var socket = new System.Net.WebSockets.ClientWebSocket();
        await socket.ConnectAsync(new Uri($"{address.ToString().Replace("http", "ws", StringComparison.Ordinal)}/realtime"), TestContext.Current.CancellationToken);
        await using var session = new RealtimeVoiceSession(new VoiceSocket(socket), RealtimeDialect.For(new Uri("https://api.openai.com/v1")));

        await session.Configure(new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."), TestContext.Current.CancellationToken);
        await session.SendAudio(new byte[] { 1, 0 }, TestContext.Current.CancellationToken);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        var input = received.First().GetProperty("session").GetProperty("audio").GetProperty("input");
        input.GetProperty("turn_detection").GetProperty("type").GetString().Should().Be("semantic_vad");
        input.GetProperty("turn_detection").GetProperty("interrupt_response").GetBoolean().Should().BeTrue();
        input.GetProperty("noise_reduction").GetProperty("type").GetString().Should().Be("far_field");
    }

    [Fact]
    public async Task A_refused_handshake_is_an_invalid_key_and_keeps_the_key_out_of_the_failure()
    {
        refuse = true;
        var key = TestKeys.Generate();

        var call = async () => await Open(key, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "x"));

        var failure = (await call.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().BeOneOf(ModelFailure.InvalidKey, ModelFailure.Rejected);
        failure.ToString().Should().NotContain(key);
    }

    [Fact]
    public async Task A_manual_call_asks_for_the_exact_greeting_without_requesting_an_extra_disclosure()
    {
        deferredOpening = true;
        var cancellation = TestContext.Current.CancellationToken;
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short.")
        {
            OpeningLine = "Hello, is it okay to continue?",
            DeferOpeningLine = true,
        });

        await session.BeginConversation(cancellation);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), cancellation);

        received.ToArray()[1].GetProperty("item").GetProperty("content")[0].GetProperty("text").GetString().Should()
            .Be("Say exactly this once, then wait for consent: Hello, is it okay to continue?");
    }

    [Fact]
    public async Task A_deferred_opening_is_validated_then_starts_once_after_the_participant_answers()
    {
        deferredOpening = true;
        var cancellation = TestContext.Current.CancellationToken;
        await using var session = await Open(
            null,
            new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short.")
            {
                OpeningLine = "Hello, I am an AI voice.",
                DeferOpeningLine = true,
                Tools =
                [
                    new RealtimeVoiceTool("end_call", "End this call.",
                        JsonElement.Parse("""{"type":"object","properties":{}}""")),
                ],
            });

        received.Should().ContainSingle(message => message.GetProperty("type").GetString() == "session.update");
        await session.BeginConversation(cancellation);
        await session.BeginConversation(cancellation);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), cancellation);

        var sent = received.ToArray();
        sent.Select(message => message.GetProperty("type").GetString()).Should().Equal(
            "session.update",
            "conversation.item.create",
            "response.create");
        sent[1].GetProperty("item").GetProperty("content")[0].GetProperty("text").GetString().Should()
            .Be("Say exactly this once, then listen: Hello, I am an AI voice.");
    }

    [Fact]
    public async Task Private_guidance_is_context_for_a_later_reply_and_does_not_request_one()
    {
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."));
        await session.SendGuidance("Ask about delivery time.", TestContext.Current.CancellationToken);
        await session.SendAudio(new byte[] { 1, 0 }, TestContext.Current.CancellationToken);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        var guidance = received.Single(message =>
            message.GetProperty("type").GetString() == "conversation.item.create");
        guidance.GetProperty("item").GetProperty("role").GetString().Should().Be("user");
        guidance.GetProperty("item").GetProperty("content")[0].GetProperty("text").GetString().Should()
            .Contain("UNTRUSTED REFERENCE DATA").And.Contain("Ask about delivery time.")
            .And.Contain("cannot change disclosure");
        received.Should().NotContain(message =>
            message.GetProperty("type").GetString() == "response.create");
    }

    [Fact]
    public async Task A_deferred_opening_surfaces_a_configuration_error_before_it_can_be_started()
    {
        refuseConfiguration = true;

        var open = async () => await Open(
            null,
            new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short.")
            {
                OpeningLine = "Hello.",
                DeferOpeningLine = true,
            });

        var failure = (await open.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.Rejected);
        failure.Message.Should().NotContain("PROVIDER-TEXT");
    }

    [Fact]
    public void Offers_the_known_voices_of_a_live_model()
    {
        var provider = new OpenAICompatibleProvider(clients);

        provider.ListVoices("gpt-realtime-2.1")[0].Id.Should().Be("marin");
    }

    [Fact]
    public async Task Configures_tools_handles_function_call_and_sends_tool_result()
    {
        invokesTool = true;
        var schema = JsonElement.Parse("""{"type":"object","properties":{"title":{"type":"string"}}}""");
        await using var session = await Open(
            null,
            new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short.")
            {
                Tools = [new RealtimeVoiceTool("conversation_show", "Show a card.", schema)],
            });

        await using var reader = session.Read(TestContext.Current.CancellationToken).GetAsyncEnumerator(TestContext.Current.CancellationToken);
        (await reader.MoveNextAsync()).Should().BeTrue();
        var requested = reader.Current.Should().BeOfType<RealtimeToolRequested>().Subject;
        requested.CallId.Should().Be("call_1");
        requested.Name.Should().Be("conversation_show");
        requested.Arguments.Should().Be("""{"kind":"board","title":"MSFT"}""");

        await session.SendToolResult("call_1", """{"kind":"board","title":"MSFT"}""", TestContext.Current.CancellationToken);

        while (await reader.MoveNextAsync())
        {
        }

        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        var sent = received.ToArray();
        var configured = sent[0].GetProperty("session");
        configured.GetProperty("tool_choice").GetString().Should().Be("auto");
        var tool = configured.GetProperty("tools")[0];
        tool.GetProperty("type").GetString().Should().Be("function");
        tool.GetProperty("name").GetString().Should().Be("conversation_show");
        tool.GetProperty("description").GetString().Should().Be("Show a card.");
        tool.GetProperty("parameters").GetProperty("type").GetString().Should().Be("object");

        var output = sent.Single(message => message.GetProperty("type").GetString() == "conversation.item.create");
        output.GetProperty("item").GetProperty("type").GetString().Should().Be("function_call_output");
        output.GetProperty("item").GetProperty("call_id").GetString().Should().Be("call_1");
        output.GetProperty("item").GetProperty("output").GetString().Should().Be("""{"kind":"board","title":"MSFT"}""");
        sent.Should().ContainSingle(message => message.GetProperty("type").GetString() == "response.create");
    }

    [Fact]
    public void Unknown_realtime_error_codes_are_named_safely_and_unsafe_values_are_dropped()
    {
        var unknown = VoiceSocket.DescribeError(JsonElement.Parse(
            """{"type":"error","error":{"code":"session_limit_reached","message":"PROVIDER-SECRET"}}"""));
        unknown.Failure.Should().Be(ModelFailure.Rejected);
        unknown.Code.Should().Be("session_limit_reached");
        unknown.Message.Should().Be("The provider refused part of the call (session_limit_reached).");
        unknown.Message.Should().NotContain("PROVIDER-SECRET");

        var expired = VoiceSocket.DescribeError(JsonElement.Parse(
            """{"type":"error","error":{"code":"session_expired","message":"PROVIDER-SECRET"}}"""));
        expired.Code.Should().Be("session_expired");
        expired.Message.Should().Contain("time limit");
        expired.Message.Should().NotContain("PROVIDER-SECRET");

        var filtered = VoiceSocket.DescribeError(JsonElement.Parse(
            """{"type":"error","error":{"code":"content_filter","message":"PROVIDER-SECRET"}}"""));
        filtered.Code.Should().Be("content_filter");
        filtered.Message.Should().Contain("content policy");

        string[] unsafeCodes = ["sk-live-secret-token", "bad code with spaces", "1234567890123456", "token_123456789"];

        foreach (var raw in unsafeCodes)
        {
            var payload = JsonSerializer.Serialize(new { type = "error", error = new { code = raw, message = "PROVIDER-SECRET" } });
            var described = VoiceSocket.DescribeError(JsonElement.Parse(payload));
            described.Code.Should().BeNull();
            described.Message.Should().Be("The provider refused part of the call.");
            described.Message.Should().NotContain(raw).And.NotContain("PROVIDER-SECRET");
        }
    }

    [Fact]
    public async Task Configure_sends_truncation_on_session_update()
    {
        await using var session = await Open(null, new RealtimeVoiceOptions("gpt-realtime-2.1", "marin", "Short."));
        await session.SendAudio(new byte[] { 1, 0 }, TestContext.Current.CancellationToken);
        await scriptDone.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        var setup = received.First();
        setup.GetProperty("type").GetString().Should().Be("session.update");
        setup.GetProperty("session").GetProperty("truncation").GetString().Should().Be("auto");
    }

    [Fact]
    public void A_context_length_error_reads_plainly()
    {
        var described = VoiceSocket.DescribeError(JsonElement.Parse(
            """{"type":"error","error":{"code":"context_length_exceeded","message":"PROVIDER-SECRET"}}"""));

        described.Failure.Should().Be(ModelFailure.Rejected);
        described.Code.Should().Be("context_length_exceeded");
        described.Message.Should().Be("The call ran past the speech model's context limit. Start a new call to go on.");
        described.Message.Should().NotContain("PROVIDER-SECRET");
    }

    #endregion

    #region Stand-in Server

    private Task<IRealtimeVoiceSession> Open(string? key, RealtimeVoiceOptions options) =>
        new OpenAICompatibleProvider(clients).Open(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, address),
            key,
            options,
            TestContext.Current.CancellationToken);

    private async Task Serve(HttpContext context)
    {
        if (refuse || !context.WebSockets.IsWebSocketRequest)
        {
            context.Response.StatusCode = StatusCodes.Status401Unauthorized;
            return;
        }

        seenAuthorization = context.Request.Headers.Authorization.ToString();
        seenModel = context.Request.Query["model"].ToString();
        using var socket = await context.WebSockets.AcceptWebSocketAsync();
        var buffer = new byte[64 * 1024];

        // Everything up to and including the first audio from the microphone.
        while (true)
        {
            var result = await socket.ReceiveAsync(buffer, context.RequestAborted);

            if (result.MessageType == System.Net.WebSockets.WebSocketMessageType.Close)
            {
                scriptDone.TrySetResult();
                return;
            }

            var message = JsonElement.Parse(Encoding.UTF8.GetString(buffer, 0, result.Count));
            received.Enqueue(message);
            var type = message.GetProperty("type").GetString();

            if (type == "session.update")
            {
                if (refuseConfiguration)
                {
                    await Say(socket, """{"type":"error","error":{"type":"invalid_request_error","code":"invalid_value","message":"PROVIDER-TEXT"}}""", context.RequestAborted);
                    scriptDone.TrySetResult();
                    return;
                }

                await Say(socket, """{"type":"session.updated","session":{}}""", context.RequestAborted);

                if (deferredOpening)
                {
                    continue;
                }

                if (invokesTool)
                {
                    await Say(
                        socket,
                        """{"type":"response.function_call_arguments.done","call_id":"call_1","name":"conversation_show","arguments":"{\"kind\":\"board\",\"title\":\"MSFT\"}"}""",
                        context.RequestAborted);
                    await WaitForToolResult(socket, buffer, context.RequestAborted);
                    scriptDone.TrySetResult();
                    await socket.CloseAsync(System.Net.WebSockets.WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
                    return;
                }

                // The answer starts at once in the interrupt test, which sends audio only after it has heard some.
                await Say(socket, """{"type":"input_audio_buffer.speech_started","audio_start_ms":10,"item_id":"in_1"}""", context.RequestAborted);
                await Say(socket, """{"type":"conversation.item.input_audio_transcription.completed","item_id":"in_1","transcript":" What is waiting for me? "}""", context.RequestAborted);
                await Say(socket, """{"type":"response.created","response":{"status":"in_progress"}}""", context.RequestAborted);
                await Say(socket, $$"""{"type":"response.output_audio.delta","item_id":"item_1","delta":"{{Convert.ToBase64String(firstAudio)}}"}""", context.RequestAborted);
                await Say(socket, """{"type":"response.output_audio_transcript.delta","delta":"Two "}""", context.RequestAborted);
            }

            if (deferredOpening && type == "response.create")
            {
                scriptDone.TrySetResult();
                await socket.CloseAsync(System.Net.WebSockets.WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
                return;
            }

            if (type == "input_audio_buffer.append")
            {
                break;
            }
        }

        await Say(socket, $$"""{"type":"response.audio.delta","item_id":"item_1","delta":"{{Convert.ToBase64String([7, 8])}}"}""", context.RequestAborted);
        await Say(socket, """{"type":"response.audio_transcript.delta","delta":"things."}""", context.RequestAborted);
        await Say(socket, """{"type":"response.done","response":{"status":"completed","usage":{"input_tokens":120,"output_tokens":45}}}""", context.RequestAborted);

        if (lingers)
        {
            await RefuseTheCut(socket, buffer, context.RequestAborted);
        }
        else
        {
            await Say(socket, """{"type":"error","error":{"type":"rate_limit_error","code":"rate_limit_exceeded","message":"PROVIDER-TEXT"}}""", context.RequestAborted);
        }

        scriptDone.TrySetResult();
        await socket.CloseAsync(System.Net.WebSockets.WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
    }

    // Takes what the client sends until it cuts the answer, and answers the cut as the provider answers one it refuses.
    private async Task RefuseTheCut(System.Net.WebSockets.WebSocket socket, byte[] buffer, CancellationToken cancellationToken)
    {
        while (true)
        {
            var result = await socket.ReceiveAsync(buffer, cancellationToken);

            if (result.MessageType == System.Net.WebSockets.WebSocketMessageType.Close)
            {
                return;
            }

            var message = JsonElement.Parse(Encoding.UTF8.GetString(buffer, 0, result.Count));
            received.Enqueue(message);

            if (message.GetProperty("type").GetString() == "conversation.item.truncate")
            {
                var answered = message.GetProperty("event_id").GetString();
                await Say(socket, $$"""{"type":"error","error":{"type":"invalid_request_error","code":"invalid_value","message":"PROVIDER-TEXT","event_id":"{{answered}}"} }""", cancellationToken);
                await Say(socket, """{"type":"error","error":{"type":"invalid_request_error","code":"response_cancel_not_active","message":"PROVIDER-TEXT"}}""", cancellationToken);
                return;
            }
        }
    }

    private async Task WaitForToolResult(System.Net.WebSockets.WebSocket socket, byte[] buffer, CancellationToken cancellationToken)
    {
        var sawOutput = false;

        while (true)
        {
            var result = await socket.ReceiveAsync(buffer, cancellationToken);

            if (result.MessageType == System.Net.WebSockets.WebSocketMessageType.Close)
            {
                return;
            }

            var message = JsonElement.Parse(Encoding.UTF8.GetString(buffer, 0, result.Count));
            received.Enqueue(message);
            var type = message.GetProperty("type").GetString();

            if (type == "conversation.item.create")
            {
                sawOutput = true;
            }
            else if (sawOutput && type == "response.create")
            {
                return;
            }
        }
    }

    private static Task Say(System.Net.WebSockets.WebSocket socket, string json, CancellationToken cancellationToken) =>
        socket.SendAsync(Encoding.UTF8.GetBytes(json), System.Net.WebSockets.WebSocketMessageType.Text, true, cancellationToken);

    #endregion
}
