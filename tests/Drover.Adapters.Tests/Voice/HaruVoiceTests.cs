namespace Drover.Adapters.Tests.Voice;

public sealed class HaruVoiceTests
{
    #region Private Fields

    private const int FrameBytes = 6400;
    private static readonly TimeSpan testTimeout = TimeSpan.FromSeconds(15);

    #endregion

    #region Tests

    [Fact]
    public async Task The_duplex_call_primes_with_silence_and_streams_audio_and_words()
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        timeout.CancelAfter(testTimeout);
        var token = timeout.Token;
        var received = new TaskCompletionSource<(string Duplex, string AutostartModel, JsonElement Setup, JsonElement Prime, JsonElement Mic)>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = await Start(async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            var setup = await Receive(socket, token);
            await Send(socket, new { type = "session.created" }, token);
            var prime = await Receive(socket, token);
            var mic = await Receive(socket, token);
            received.SetResult((context.Request.Query["duplex"].ToString(), context.Request.Query["model"].ToString(), setup, prime, mic));

            var audible = new byte[FrameBytes];
            BinaryPrimitives.WriteInt16LittleEndian(audible, 24_000);
            await Send(socket, new { type = "response.output_audio_transcript.delta", delta = "Hello." }, token);
            await Send(socket, Audio(audible), token);

            for (var frame = 0; frame < 8; frame++)
            {
                await Send(socket, Audio(new byte[FrameBytes]), token);
            }

            await Send(socket, new { type = "error", error = new { code = "rate_limit_exceeded", message = "upstream details" } }, token);
            await socket.CloseOutputAsync(System.Net.WebSockets.WebSocketCloseStatus.NormalClosure, null, token);
        }, token);

        var options = new RealtimeVoiceOptions("higurashi-ai/Haru-4B", "default", "You are Atlas.")
        {
            History = [new RealtimeTurn(false, "We discussed a train.")],
        };
        await using var call = await Open(server, options, token);
        await call.SendAudio(new byte[] { 0, 128, 0, 64, 0, 0 }, token);
        await call.Interrupt(200, token);
        List<RealtimeVoiceEvent> events = [];
        await foreach (var happened in call.Read(token))
        {
            events.Add(happened);
        }

        var (duplex, autostartModel, setup, prime, mic) = await received.Task.WaitAsync(token);
        duplex.Should().Be("1");
        autostartModel.Should().BeEmpty("a model in the URL would start a session before its settings arrive");
        setup.GetProperty("type").GetString().Should().Be("session.update");
        var configured = setup.GetProperty("session");
        configured.GetProperty("model").GetString().Should().Be(options.Model);
        configured.GetProperty("input_audio_format").GetString().Should().Be("pcm_f32le");
        configured.GetProperty("instructions").GetString().Should().Contain("You are Atlas.").And.Contain("We discussed a train.");
        prime.GetProperty("audio").GetBytesFromBase64().Should().HaveCount(2 * FrameBytes).And.OnlyContain(sample => sample == 0);
        mic.GetProperty("format").GetString().Should().Be("pcm_f32le");
        mic.GetProperty("sample_rate_hz").GetInt32().Should().Be(24_000);

        var pcm = mic.GetProperty("audio").GetBytesFromBase64();
        BinaryPrimitives.ReadSingleLittleEndian(pcm).Should().Be(-1);
        BinaryPrimitives.ReadSingleLittleEndian(pcm.AsSpan(4)).Should().Be(0.5f);
        BinaryPrimitives.ReadSingleLittleEndian(pcm.AsSpan(8)).Should().Be(0);
        events.OfType<RealtimeAudioOut>().Should().HaveCount(6);
        events.OfType<RealtimeBotSaying>().Should().ContainSingle().Which.Text.Should().Be("Hello.");
        events.OfType<RealtimeBotSaid>().Should().ContainSingle().Which.Text.Should().Be("Hello.");
        var failure = events.OfType<RealtimeFailed>().Should().ContainSingle().Which;
        failure.Failure.Should().Be(ModelFailure.RetryLater);
        failure.Message.Should().NotContain("upstream details");
    }

    [Fact]
    public async Task The_duplex_call_surfaces_a_failed_setup_before_it_opens()
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        timeout.CancelAfter(testTimeout);
        var token = timeout.Token;
        await using var server = await Start(async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            await Receive(socket, token);
            await Send(socket, new { type = "error", error = new { code = "server_error", message = "upstream details" } }, token);
        }, token);

        var open = () => Open(server, new RealtimeVoiceOptions("higurashi-ai/Haru-4B", "default", "Atlas"), token);
        var refused = await open.Should().ThrowAsync<ModelProviderException>();
        refused.Which.Failure.Should().Be(ModelFailure.Unreachable);
        refused.Which.Message.Should().NotContain("upstream details");
    }

    #endregion

    #region Private Methods

    private static async Task<WebApplication> Start(RequestDelegate serve, CancellationToken cancellationToken)
    {
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        var server = builder.Build();
        server.UseWebSockets();
        server.Map("/v1/realtime", serve);
        await server.StartAsync(cancellationToken);
        return server;
    }

    private static async Task<IRealtimeVoiceSession> Open(WebApplication server, RealtimeVoiceOptions options, CancellationToken cancellationToken)
    {
        await using var services = new ServiceCollection().AddOperatorSpeech().Services.BuildServiceProvider();
        var provider = services.GetRequiredService<IRealtimeVoice>();
        var address = new Uri($"{server.Urls.First()}/v1");
        return await provider.Open(new ModelEndpoint(ModelConnectionKinds.ServerHaru, address), null, options, cancellationToken);
    }

    private static object Audio(byte[] samples) => new
    {
        type = "response.output_audio.delta",
        delta = Convert.ToBase64String(samples),
    };

    private static async Task<JsonElement> Receive(System.Net.WebSockets.WebSocket socket, CancellationToken cancellationToken)
    {
        var buffer = new byte[4096];
        using var stream = new MemoryStream();
        ValueWebSocketReceiveResult received;
        do
        {
            received = await socket.ReceiveAsync(buffer.AsMemory(), cancellationToken);
            await stream.WriteAsync(buffer.AsMemory(0, received.Count), cancellationToken);
        }
        while (!received.EndOfMessage);

        return JsonElement.Parse(stream.ToArray());
    }

    private static ValueTask Send(System.Net.WebSockets.WebSocket socket, object message, CancellationToken cancellationToken) =>
        socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(message).AsMemory(), System.Net.WebSockets.WebSocketMessageType.Text, true, cancellationToken);

    #endregion
}
