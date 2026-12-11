namespace Drover.Adapters.Tests.Voice;

public sealed class SimliAvatarTests
{
    #region Tests

    [Fact]
    public async Task Opens_only_after_Simli_signals_that_it_is_ready_for_audio()
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(10));
        var token = deadline.Token;
        var mediaReady = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var allowStart = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var audio = new TaskCompletionSource<byte[]>(TaskCreationOptions.RunContinuationsAsynchronously);
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map("/compose/webrtc/p2p", async context =>
        {
            try
            {
                context.Request.Query["enableSFU"].ToString().Should().Be("true");
                using var socket = await context.WebSockets.AcceptWebSocketAsync();
                await using var peer = new PeerConnection(new PeerConnectionOptions
                {
                    LocalEndPoint = new IPEndPoint(IPAddress.Loopback, 0),
                    DataChannels = false,
                    AudioDirection = SdpDirection.SendOnly,
                });
                var buffer = new byte[8192];
                var offer = await socket.ReceiveAsync(buffer.AsMemory(), token);
                using var signal = JsonDocument.Parse(buffer.AsMemory(0, offer.Count));
                var answer = peer.CreateAnswer(signal.RootElement.GetProperty("sdp").GetString()!);
                var reply = JsonSerializer.SerializeToUtf8Bytes(new { type = "answer", sdp = answer });
                await socket.SendAsync(reply.AsMemory(), WebSocketMessageType.Text, true, token);
                await peer.ConnectAsync(token);
                mediaReady.SetResult();
                await allowStart.Task.WaitAsync(token);
                await socket.SendAsync("START"u8.ToArray().AsMemory(), WebSocketMessageType.Text, true, token);
                var speech = await socket.ReceiveAsync(buffer.AsMemory(), token);
                speech.MessageType.Should().Be(WebSocketMessageType.Binary);
                audio.SetResult(buffer[..speech.Count]);
                await socket.ReceiveAsync(buffer.AsMemory(), token);
                await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, token);
            }
            catch (Exception failure)
            {
                mediaReady.TrySetException(failure);
                audio.TrySetException(failure);
                throw;
            }
        });
        await server.StartAsync(token);
        var address = new UriBuilder(server.Urls.Single()) { Scheme = "ws", Path = "/compose/webrtc/p2p" }.Uri;
        var client = new PeerConnection(new PeerConnectionOptions
        {
            LocalEndPoint = new IPEndPoint(IPAddress.Loopback, 0),
            DataChannels = false,
            AudioDirection = SdpDirection.ReceiveOnly,
        });
        var opening = SimliAvatar.ConnectPeer(address, Guid.NewGuid().ToString("N"), client, NullLogger.Instance, token);

        try
        {
            await mediaReady.Task.WaitAsync(token);
            await Assert.ThrowsAsync<TimeoutException>(
                () => opening.WaitAsync(TimeSpan.FromMilliseconds(250), token));
            allowStart.SetResult();
            await using var avatar = await opening;
            await avatar.Speak(new byte[] { 1, 0, 2, 0 }, token);
            (await audio.Task.WaitAsync(token)).Should().Equal(1, 0, 2, 0);
        }
        finally
        {
            await deadline.CancelAsync();
        }
    }

    [Fact]
    public async Task Pictures_say_whether_Simli_reported_the_face_talking()
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(15));
        var token = deadline.Token;
        var says = Channel.CreateUnbounded<string>();
        var pictures = Channel.CreateUnbounded<bool>();
        VideoCodecCapability[] codecs =
        [
            new()
            {
                Codec = VideoCodec.H264,
                PayloadType = 102,
                H264ProfileLevelId = "42e01f",
                H264PacketizationMode = 1,
                H264LevelAsymmetryAllowed = true,
            },
        ];
        var builder = WebApplication.CreateSlimBuilder();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Logging.ClearProviders();
        await using var server = builder.Build();
        server.UseWebSockets();
        server.Map("/compose/webrtc/p2p", async context =>
        {
            using var socket = await context.WebSockets.AcceptWebSocketAsync();
            await using var peer = new PeerConnection(new PeerConnectionOptions
            {
                LocalEndPoint = new IPEndPoint(IPAddress.Loopback, 0),
                DataChannels = false,
                AudioDirection = SdpDirection.SendOnly,
                VideoDirection = SdpDirection.SendOnly,
                VideoCodecs = codecs,
            });
            var buffer = new byte[16 * 1024];
            var offer = await socket.ReceiveAsync(buffer.AsMemory(), token);
            using var signal = JsonDocument.Parse(buffer.AsMemory(0, offer.Count));
            var answer = peer.CreateAnswer(signal.RootElement.GetProperty("sdp").GetString()!);
            var reply = JsonSerializer.SerializeToUtf8Bytes(new { type = "answer", sdp = answer });
            await socket.SendAsync(reply.AsMemory(), WebSocketMessageType.Text, true, token);
            await peer.ConnectAsync(token);
            await socket.SendAsync("START"u8.ToArray().AsMemory(), WebSocketMessageType.Text, true, token);

            // A synthetic 32 × 32 red IDR with its parameter sets in one STAP-A packet, sent steadily.
            var packet = Convert.FromBase64String("eAAVZ0LACtkJbARAAAADAEAAAAejxImSAAVoy4PLIAAWZYiEBLxGKAAKi8cAASjY4AAvrSddeA==");
            var timestamp = 0u;
            while (true)
            {
                while (says.Reader.TryRead(out var said))
                {
                    await socket.SendAsync(Encoding.UTF8.GetBytes(said).AsMemory(), WebSocketMessageType.Text, true, token);
                }

                timestamp += 3000;
                await peer.SendVideoRtpAsync(packet, timestamp, marker: true, cancellationToken: token);
                await Task.Delay(TimeSpan.FromMilliseconds(20), token);
            }
        });
        await server.StartAsync(token);
        var address = new UriBuilder(server.Urls.Single()) { Scheme = "ws", Path = "/compose/webrtc/p2p" }.Uri;
        var client = new PeerConnection(new PeerConnectionOptions
        {
            LocalEndPoint = new IPEndPoint(IPAddress.Loopback, 0),
            DataChannels = false,
            AudioDirection = SdpDirection.ReceiveOnly,
            VideoDirection = SdpDirection.ReceiveOnly,
            VideoCodecs = codecs,
        });

        try
        {
            await using var avatar = await SimliAvatar.ConnectPeer(
                address, Guid.NewGuid().ToString("N"), client, NullLogger.Instance, token);
            var watching = Watch(avatar);

            (await NextPicture()).Should().BeFalse("a face says nothing until it is given speech");
            says.Writer.TryWrite("SPEAK");
            await PicturesUntil(talking: true);
            says.Writer.TryWrite("SILENT");
            await PicturesUntil(talking: false);
            await deadline.CancelAsync();
            // The video ends with the call, by cancellation or cleanly when the peer closed first: either is an end.
            await Task.WhenAny(watching);
        }
        finally
        {
            says.Writer.TryComplete();
            await deadline.CancelAsync();
        }

        async Task Watch(ILiveAvatar avatar)
        {
            await foreach (var frame in avatar.Video(token))
            {
                pictures.Writer.TryWrite(frame.Speaking is true);
            }
        }

        async Task<bool> NextPicture()
        {
            return await pictures.Reader.ReadAsync(token);
        }

        // The word arrives on the signaling socket beside the pictures, so a picture already on its way may precede it.
        async Task PicturesUntil(bool talking)
        {
            while (await NextPicture() != talking)
            {
                token.ThrowIfCancellationRequested();
            }
        }
    }

    #endregion
}
