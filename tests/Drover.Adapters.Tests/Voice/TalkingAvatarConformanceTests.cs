namespace Drover.Adapters.Tests.Voice;

public sealed class TalkingAvatarConformanceTests : LiveAvatarConformance
{
    #region Public Methods

    [Fact]
    public async Task Pictures_say_whether_the_face_was_saying_a_reply()
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(15));
        var token = timeout.Token;
        var subject = await Start(token);
        await using var wire = (ProviderWire)subject.Wire;
        await using var avatar = subject.Avatar;
        await using var frames = avatar.Video(token).GetAsyncEnumerator(token);

        // The video is only read while someone is watching it.
        var first = frames.MoveNextAsync().AsTask();
        await Task.WhenAll(first, subject.ProduceFrame(token));
        (await first).Should().BeTrue();
        frames.Current.Speaking.Should().BeFalse("a face says nothing until it is given speech");
        var producing = wire.ProducePictures(token);

        await wire.Say(new { type = "speech_started" }, token);
        await PicturesUntil(talking: true);
        await wire.Say(new { type = "speech_ended", playedMs = 120 }, token);
        await PicturesUntil(talking: false);
        await wire.Say(new { type = "speech_started" }, token);
        await PicturesUntil(talking: true);
        await wire.Say(new { type = "cleared", playedMs = 40 }, token);
        await PicturesUntil(talking: false);
        await timeout.CancelAsync();
        // The pump ends with the test, by cancellation or by its peer closing first: either is an end.
        await Task.WhenAny(producing);

        async Task<LiveAvatarFrame> NextPicture()
        {
            (await frames.MoveNextAsync()).Should().BeTrue();
            return frames.Current;
        }

        // The word arrives on the control socket beside the pictures, so a picture already on its way may precede it.
        async Task PicturesUntil(bool talking)
        {
            while ((await NextPicture()).Speaking != talking)
            {
                token.ThrowIfCancellationRequested();
            }
        }
    }

    #endregion

    #region Overrides

    protected override async Task<LiveAvatarUnderTest> Start(CancellationToken cancellationToken)
    {
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var connecting = new TcpClient();
        await connecting.ConnectAsync((IPEndPoint)listener.LocalEndpoint, cancellationToken);
        var accepted = await listener.AcceptTcpClientAsync(cancellationToken);

        // The managed WebSockets own these streams once created.
        var client = WebSocket.CreateFromStream(connecting.GetStream(), isServer: false, subProtocol: null,
            keepAliveInterval: Timeout.InfiniteTimeSpan);
        var provider = WebSocket.CreateFromStream(accepted.GetStream(), isServer: true, subProtocol: null,
            keepAliveInterval: Timeout.InfiniteTimeSpan);
        var key = Guid.NewGuid().ToString("N");
        using var stun = new UdpClient(new IPEndPoint(IPAddress.Loopback, 0));
        var stunPort = ((IPEndPoint)stun.Client.LocalEndPoint!).Port;
        var peer = new PeerConnection(new PeerConnectionOptions
        {
            LocalEndPoint = new IPEndPoint(IPAddress.Loopback, 0),
            DataChannels = false,
            AudioDirection = SdpDirection.SendOnly,
            VideoDirection = SdpDirection.SendOnly,
            VideoCodecs =
            [
                new() { Codec = VideoCodec.H264, PayloadType = 102, H264ProfileLevelId = "42e01f",
                    H264PacketizationMode = 1, H264LevelAsymmetryAllowed = true },
            ],
        });
        var log = new AvatarLog();
        var wire = new ProviderWire(provider, peer, log);
        try
        {
            var opening = TalkingAvatarSession.Start(client, new IPEndPoint(IPAddress.Loopback, 0), key, "ava4",
                IPAddress.IsLoopback, log, cancellationToken,
                IceServerUri.Parse($"stun:127.0.0.1:{stunPort}"));
            var connectingMedia = wire.Connect(key, cancellationToken);
            await wire.Started.Task.WaitAsync(cancellationToken);
            await RejectStunCandidate(stun, cancellationToken);
            await log.InvalidStun.Task.WaitAsync(cancellationToken);
            await connectingMedia;
            var avatar = await opening;
            return new(avatar, wire, wire.Speech, wire.Interrupted, wire.ProduceFrame);
        }
        catch
        {
            client.Dispose();
            await wire.DisposeAsync();
            throw;
        }
    }

    #endregion

    #region Private Methods

    private static async Task RejectStunCandidate(UdpClient stun, CancellationToken cancellationToken)
    {
        var binding = await stun.ReceiveAsync(cancellationToken);
        var response = new byte[24];
        binding.Buffer.AsSpan(0, 20).CopyTo(response);
        BinaryPrimitives.WriteUInt16BigEndian(response, 0x0101);
        BinaryPrimitives.WriteUInt16BigEndian(response.AsSpan(2), 4);
        // A comprehension-required attribute the WebRTC library doesn't recognize.
        BinaryPrimitives.WriteUInt16BigEndian(response.AsSpan(20), 0x0003);
        await stun.SendAsync(response, binding.RemoteEndPoint, cancellationToken);
    }

    #endregion

    #region Nested Types

    private sealed class AvatarLog : ILogger
    {
        #region Properties

        public TaskCompletionSource InvalidStun { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource InvalidFrame { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Interface Implementations

        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception,
            Func<TState, Exception?, string> formatter)
        {
            var message = formatter(state, exception);
            if (message.StartsWith("Talking Avatar will continue without a STUN candidate", StringComparison.Ordinal)
                && message.Contains(nameof(InvalidDataException), StringComparison.Ordinal))
            {
                InvalidStun.TrySetResult();
            }

            if (message.StartsWith("Live avatar could not decode a frame", StringComparison.Ordinal)
                && message.Contains(nameof(InvalidDataException), StringComparison.Ordinal))
            {
                InvalidFrame.TrySetResult();
            }
        }

        #endregion
    }

    private sealed class ProviderWire(WebSocket socket, PeerConnection peer, AvatarLog log) : IAsyncDisposable
    {
        #region Properties

        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        // A synthetic 32 × 32 red IDR with its parameter sets in one STAP-A packet.
        private static byte[] Picture { get; } =
            Convert.FromBase64String("eAAVZ0LACtkJbARAAAADAEAAAAejxImSAAVoy4PLIAAWZYiEBLxGKAAKi8cAASjY4AAvrSddeA==");

        #endregion

        #region Public Methods

        public async Task Connect(string key, CancellationToken cancellationToken)
        {
            var start = await Read(cancellationToken);
            start.GetProperty("type").GetString().Should().Be("start");
            start.GetProperty("apiKey").GetString().Should().Be(key);
            start.GetProperty("avatar").GetString().Should().Be("ava4");
            start.GetProperty("sampleRate").GetInt32().Should().Be(16_000);
            start.GetProperty("output").GetString().Should().Be("direct");
            Started.TrySetResult();
            await Send(new { type = "ready" }, cancellationToken);

            var view = await Read(cancellationToken);
            view.GetProperty("type").GetString().Should().Be("view");
            peer.CompleteGathering();
            await Send(new
            {
                type = "view_offer",
                id = view.GetProperty("id").GetString(),
                viewId = "sample-view",
                sdp = peer.CreateOffer()
            }, cancellationToken);

            var answer = await Read(cancellationToken);
            answer.GetProperty("type").GetString().Should().Be("view_answer");
            answer.GetProperty("viewId").GetString().Should().Be("sample-view");
            peer.SetRemoteAnswer(answer.GetProperty("sdp").GetString()!);
            await Send(new { type = "view_ready", id = answer.GetProperty("id").GetString() }, cancellationToken);
            await peer.ConnectAsync(cancellationToken);
        }

        public async Task<byte[]> Speech(CancellationToken cancellationToken)
        {
            var bytes = new byte[1024];
            var result = await socket.ReceiveAsync(bytes.AsMemory(), cancellationToken);
            result.MessageType.Should().Be(WebSocketMessageType.Binary);
            result.EndOfMessage.Should().BeTrue();
            bytes.Take(12).Should().Equal(0, 0, 0, 0, 0, 0, 0, 0, 128, 62, 0, 0);
            return bytes[12..result.Count];
        }

        public async Task Interrupted(CancellationToken cancellationToken) =>
            (await Read(cancellationToken)).GetProperty("type").GetString().Should().Be("clear");

        public Task Say<T>(T message, CancellationToken cancellationToken) => Send(message, cancellationToken);

        public async Task ProduceFrame(CancellationToken cancellationToken)
        {
            var packet = Picture;
            // The first RTP marker establishes the access-unit boundary. An access-unit delimiter
            // by itself has no picture and must not stop the subsequent keyframes from arriving.
            byte[] delimiter = [0x09, 0xf0];
            await peer.SendVideoRtpAsync(delimiter, 0, marker: true, cancellationToken: cancellationToken);
            await Task.Delay(TimeSpan.FromMilliseconds(20), cancellationToken);
            await peer.SendVideoRtpAsync(delimiter, 3000, marker: true, cancellationToken: cancellationToken);
            await log.InvalidFrame.Task.WaitAsync(cancellationToken);
            for (var timestamp = 6000u; timestamp <= 18_000; timestamp += 3000)
            {
                await peer.SendVideoRtpAsync(packet, timestamp, marker: true, cancellationToken: cancellationToken);
                await Task.Delay(TimeSpan.FromMilliseconds(20), cancellationToken);
            }
        }

        public async Task ProducePictures(CancellationToken cancellationToken)
        {
            for (var timestamp = 21_000u; ; timestamp += 3000)
            {
                await peer.SendVideoRtpAsync(Picture, timestamp, marker: true, cancellationToken: cancellationToken);
                await Task.Delay(TimeSpan.FromMilliseconds(20), cancellationToken);
            }
        }

        public async ValueTask DisposeAsync()
        {
            socket.Dispose();
            await peer.DisposeAsync();
        }

        #endregion

        #region Private Methods

        private async Task<JsonElement> Read(CancellationToken cancellationToken)
        {
            var bytes = new byte[16 * 1024];
            var result = await socket.ReceiveAsync(bytes.AsMemory(), cancellationToken);
            result.MessageType.Should().Be(WebSocketMessageType.Text);
            result.EndOfMessage.Should().BeTrue();
            using var json = JsonDocument.Parse(bytes.AsMemory(0, result.Count));
            return json.RootElement.Clone();
        }

        private Task Send<T>(T message, CancellationToken cancellationToken) =>
            socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(message).AsMemory(),
                WebSocketMessageType.Text, true, cancellationToken).AsTask();

        #endregion
    }

    #endregion
}
