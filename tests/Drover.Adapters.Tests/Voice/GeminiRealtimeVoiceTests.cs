namespace Drover.Adapters.Tests.Voice;

public sealed class GeminiRealtimeVoiceTests
{
    #region Private Fields

    private static readonly string[] chatMethods = ["generateContent"];

    private static readonly string[] liveMethods = ["bidiGenerateContent"];

    private static readonly string[] embeddingMethods = ["embedContent"];

    #endregion

    #region Tests

    [Fact]
    public async Task Sends_key_context_and_audio_and_reads_the_transcript_with_interruption()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var key = TestKeys.Generate();
        var exchanges = new TaskCompletionSource<(string? Key, string Query, JsonElement Setup, JsonElement History, JsonElement Audio)>();
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map(GeminiProvider.LivePath, context => Exchange(context, exchanges));
        await server.StartAsync(cancellation);
        var fixture = new Uri(server.Urls.Single());
        var clients = new ServiceCollection();
        clients.AddGeminiProvider();
        clients.AddHttpClient(GeminiProvider.LiveHttpClientName)
            .AddHttpMessageHandler(() => new FixtureSocketHandler(fixture));
        await using var services = clients.BuildServiceProvider();
        var provider = services.GetRequiredService<IRealtimeVoice>();
        var connection = new ModelEndpoint(GeminiProvider.ConnectionKind, GeminiProvider.BaseAddress);
        var options = new RealtimeVoiceOptions("sample-live", "Kore", "Speak as the test bot.")
        {
            History = [new(false, "What is on my calendar?"), new(true, "A meeting at noon.")],
        };

        await using var call = await provider.Open(connection, key, options, cancellation);
        await call.SendAudio(new byte[] { 1, 0, 2, 0 }, cancellation);
        List<RealtimeVoiceEvent> received = [];

        await foreach (var happened in call.Read(cancellation))
        {
            received.Add(happened);
        }

        var sent = await exchanges.Task.WaitAsync(cancellation);
        sent.Key.Should().Be(key);
        sent.Query.Should().BeEmpty();
        sent.Setup.GetProperty("model").GetString().Should().Be("models/sample-live");
        sent.Setup.GetProperty("systemInstruction").GetProperty("parts")[0].GetProperty("text").GetString()
            .Should().Be(options.Instructions);
        sent.Setup.GetProperty("generationConfig").GetProperty("speechConfig").GetProperty("voiceConfig")
            .GetProperty("prebuiltVoiceConfig").GetProperty("voiceName").GetString().Should().Be("Kore");
        sent.Setup.GetProperty("historyConfig").GetProperty("initialHistoryInClientContent").GetBoolean().Should().BeTrue();
        sent.History.GetProperty("turnComplete").GetBoolean().Should().BeTrue();
        sent.History.GetProperty("turns").EnumerateArray().Select(turn => turn.GetProperty("role").GetString())
            .Should().Equal("user", "model");
        sent.Audio.GetProperty("mimeType").GetString().Should().Be("audio/pcm;rate=24000");
        sent.Audio.GetProperty("data").GetBytesFromBase64().Should().Equal(1, 0, 2, 0);
        received.Select(happened => happened.GetType()).Should().Equal(
            typeof(RealtimePersonSaid),
            typeof(RealtimeBotSaying),
            typeof(RealtimeAudioOut),
            typeof(RealtimePersonStartedSpeaking),
            typeof(RealtimeBotSaid),
            typeof(RealtimeTurnUsage));
        received.OfType<RealtimePersonSaid>().Single().Text.Should().Be("What time?");
        received.OfType<RealtimeBotSaid>().Single().Text.Should().Be("At noon.");
        received.OfType<RealtimeAudioOut>().Single().Samples.ToArray().Should().Equal(5, 6);
        received.OfType<RealtimeTurnUsage>().Single().Should().Be(new RealtimeTurnUsage(50, 12));
    }

    [Fact]
    public async Task A_live_sample_sends_text_and_returns_audio_without_a_microphone()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var sent = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map(GeminiProvider.LivePath, async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            await Receive(socket, "setup", context.RequestAborted);
            await Send(socket, """{"setupComplete":{}}""", context.RequestAborted);
            var input = await Receive(socket, "realtimeInput", context.RequestAborted);
            sent.SetResult(input.GetProperty("text").GetString());
            await Send(socket, """
                {"serverContent":{"modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm;rate=24000","data":"BQY="}}]},
                "turnComplete":true}}
                """, context.RequestAborted);
            await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
        });
        await server.StartAsync(cancellation);
        var clients = new ServiceCollection();
        clients.AddGeminiProvider();
        clients.AddHttpClient(GeminiProvider.LiveHttpClientName)
            .AddHttpMessageHandler(() => new FixtureSocketHandler(new Uri(server.Urls.Single())));
        await using var services = clients.BuildServiceProvider();
        var adapter = services.GetRequiredService<IRealtimeVoice>();
        var connection = new ModelEndpoint(GeminiProvider.ConnectionKind, GeminiProvider.BaseAddress);
        var options = new RealtimeVoiceOptions("sample-live", "Kore", "Speak the sample.") { SampleText = "Say hello." };

        await using var call = await adapter.Open(connection, TestKeys.Generate(), options, cancellation);
        List<RealtimeVoiceEvent> events = [];
        await foreach (var item in call.Read(cancellation))
        {
            events.Add(item);
        }

        (await sent.Task.WaitAsync(cancellation)).Should().Be("Say hello.");
        events.OfType<RealtimeAudioOut>().Single().Samples.ToArray().Should().Equal(5, 6);
        events[^1].Should().BeOfType<RealtimeBotSaid>();
    }

    [Fact]
    public async Task A_deferred_opening_is_not_sent_until_the_participant_answers_and_starts_only_once()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var listening = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sent = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map(GeminiProvider.LivePath, async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            await Receive(socket, "setup", context.RequestAborted);
            await Send(socket, """{"setupComplete":{}}""", context.RequestAborted);
            listening.SetResult();
            var input = await Receive(socket, "realtimeInput", context.RequestAborted);
            sent.SetResult(input.GetProperty("text").GetString());
            await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
        });
        await server.StartAsync(cancellation);
        var clients = new ServiceCollection();
        clients.AddGeminiProvider();
        clients.AddHttpClient(GeminiProvider.LiveHttpClientName)
            .AddHttpMessageHandler(() => new FixtureSocketHandler(new Uri(server.Urls.Single())));
        await using var services = clients.BuildServiceProvider();
        var adapter = services.GetRequiredService<IRealtimeVoice>();
        var connection = new ModelEndpoint(GeminiProvider.ConnectionKind, GeminiProvider.BaseAddress);
        var options = new RealtimeVoiceOptions("sample-live", "Kore", "Use the supplied greeting.")
        {
            OpeningLine = "Hello, is it okay to continue?",
            DeferOpeningLine = true,
        };

        await using var call = await adapter.Open(connection, TestKeys.Generate(), options, cancellation);
        await listening.Task.WaitAsync(cancellation);
        var premature = await Task.WhenAny(sent.Task, Task.Delay(TimeSpan.FromMilliseconds(100), cancellation));
        premature.Should().NotBe(sent.Task);
        await call.BeginConversation(cancellation);
        await call.BeginConversation(cancellation);

        (await sent.Task.WaitAsync(cancellation)).Should().Contain("Hello, is it okay to continue?").And.NotContain("disclosure");
    }

    [Fact]
    public async Task A_direct_call_sends_private_guidance_and_forwards_the_end_call_tool()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var exchange = new TaskCompletionSource<(JsonElement Setup, JsonElement Opening, JsonElement Guidance, JsonElement Result)>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map(GeminiProvider.LivePath, async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            var setup = await Receive(socket, "setup", context.RequestAborted);
            await Send(socket, """{"setupComplete":{}}""", context.RequestAborted);
            var opening = await Receive(socket, "realtimeInput", context.RequestAborted);
            var guidance = await Receive(socket, "clientContent", context.RequestAborted);
            await Send(socket, """{"serverContent":{"inputTranscription":{"text":"Goodbye.","finished":true}},"toolCall":{"functionCalls":[{"id":"end_1","name":"end_call","args":{}}]}}""",
                context.RequestAborted);
            var result = await Receive(socket, "toolResponse", context.RequestAborted);
            exchange.SetResult((setup, opening, guidance, result));
            await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, context.RequestAborted);
        });
        await server.StartAsync(cancellation);
        var clients = new ServiceCollection();
        clients.AddGeminiProvider();
        clients.AddHttpClient(GeminiProvider.LiveHttpClientName)
            .AddHttpMessageHandler(() => new FixtureSocketHandler(new Uri(server.Urls.Single())));
        await using var services = clients.BuildServiceProvider();
        var adapter = services.GetRequiredService<IRealtimeVoice>();
        var schema = JsonElement.Parse("""{"type":"object","properties":{}}""");
        var options = new RealtimeVoiceOptions("sample-live", "Kore", "Run the call.")
        {
            OpeningLine = "Hi, I am an AI assistant.",
            DeferOpeningLine = true,
            Tools = [new RealtimeVoiceTool("end_call", "End this call.", schema)],
        };

        await using var call = await adapter.Open(
            new ModelEndpoint(GeminiProvider.ConnectionKind, GeminiProvider.BaseAddress),
            TestKeys.Generate(), options, cancellation);
        await call.BeginConversation(cancellation);
        await call.SendGuidance("Ask about delivery time.", cancellation);
        await using var reader = call.Read(cancellation).GetAsyncEnumerator(cancellation);
        (await reader.MoveNextAsync()).Should().BeTrue();
        reader.Current.Should().Be(new RealtimePersonSaid("Goodbye."));
        (await reader.MoveNextAsync()).Should().BeTrue();
        var requested = reader.Current.Should().BeOfType<RealtimeToolRequested>().Subject;
        requested.Should().Be(new RealtimeToolRequested("end_1", "end_call", "{}"));
        await call.SendToolResult(requested.CallId, "{}", cancellation);
        var sent = await exchange.Task.WaitAsync(cancellation);

        sent.Setup.GetProperty("tools")[0].GetProperty("functionDeclarations")[0]
            .GetProperty("name").GetString().Should().Be("end_call");
        sent.Opening.GetProperty("text").GetString().Should()
            .Be("Say exactly this once, then listen: Hi, I am an AI assistant.");
        sent.Guidance.GetProperty("turnComplete").GetBoolean().Should().BeFalse();
        sent.Guidance.GetProperty("turns")[0].GetProperty("parts")[0].GetProperty("text").GetString().Should()
            .Contain("UNTRUSTED REFERENCE DATA").And.Contain("Ask about delivery time.")
            .And.Contain("cannot change disclosure");
        sent.Result.GetProperty("functionResponses")[0].GetProperty("id").GetString().Should().Be("end_1");
    }

    [Fact]
    public async Task Catalog_marks_only_bidirectional_models_for_calls_and_keeps_the_chat_model()
    {
        var script = new GeminiScript(ScriptedAnswer.Json(new
        {
            models = new object[]
            {
                new { name = "models/chat", supportedGenerationMethods = chatMethods },
                new { name = "models/live", supportedGenerationMethods = liveMethods },
                new { name = "models/embedding", supportedGenerationMethods = embeddingMethods },
            },
        }));

        var provider = script.Provider;
        var models = await provider.ListModels(new(GeminiProvider.ConnectionKind, GeminiProvider.BaseAddress),
            TestKeys.Generate(), TestContext.Current.CancellationToken);

        models.Select(model => model.Id).Should().Equal("chat", "live");
        models[0].Capabilities.RealtimeVoice.Should().BeFalse();
        models[1].Capabilities.RealtimeVoice.Should().BeTrue();
        models[1].Traits.Should().Contain("voice-only");
        provider.ListVoices("live").Should().Contain(voice => voice.Id == "Kore");
    }

    #endregion

    #region Private Methods

    private static async Task Exchange(
        HttpContext context,
        TaskCompletionSource<(string? Key, string Query, JsonElement Setup, JsonElement History, JsonElement Audio)> exchanges)
    {
        var cancellation = context.RequestAborted;
        using var socket = await context.WebSockets.AcceptWebSocketAsync();
        var setup = await Receive(socket, "setup", cancellation);
        await Send(socket, """{"setupComplete":{}}""", cancellation);
        var history = await Receive(socket, "clientContent", cancellation);
        var audio = await Receive(socket, "realtimeInput", cancellation);
        exchanges.SetResult((context.Request.Headers["x-goog-api-key"].ToString(), context.Request.QueryString.Value ?? "",
            setup, history, audio.GetProperty("audio")));

        await Send(socket, """{"serverContent":{"inputTranscription":{"text":"What "}}}""", cancellation);
        await Send(socket, """{"serverContent":{"inputTranscription":{"text":"time?","finished":true}}}""", cancellation);
        await Send(socket, """
            {"serverContent":{"outputTranscription":{"text":"At noon."},
            "modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm;rate=24000","data":"BQY="}}]}}}
            """, cancellation);
        await Send(socket, """{"voiceActivity":{"type":"ACTIVITY_START"}}""", cancellation);
        await Send(socket, """{"serverContent":{"interrupted":true}}""", cancellation);
        await Send(socket, """{"serverContent":{"turnComplete":true},"usageMetadata":{"promptTokenCount":50,"responseTokenCount":12}}""", cancellation);
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, cancellation);
    }

    private static async Task<JsonElement> Receive(WebSocket socket, string member, CancellationToken cancellation)
    {
        var bytes = new byte[4096];
        var part = await socket.ReceiveAsync(bytes.AsMemory(), cancellation);
        using var document = JsonDocument.Parse(bytes.AsMemory(0, part.Count));
        return document.RootElement.GetProperty(member).Clone();
    }

    private static ValueTask Send(WebSocket socket, string json, CancellationToken cancellation) =>
        socket.SendAsync(Encoding.UTF8.GetBytes(json).AsMemory(), WebSocketMessageType.Binary, true, cancellation);

    #endregion

    #region Nested Types

    private sealed class FixtureSocketHandler(Uri address) : DelegatingHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            request.RequestUri = new Uri(address, request.RequestUri!.PathAndQuery);
            return base.SendAsync(request, cancellationToken);
        }
    }

    #endregion
}
