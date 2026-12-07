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

    #endregion
}
