namespace Drover.Adapters.LiveAvatars;

internal sealed class TalkingAvatarSession(
    WebSocket socket,
    PeerConnection peer,
    ILogger logger,
    AvatarVideoLimits videoLimits) : ILiveAvatar
{
    #region Private Fields

    private readonly CancellationTokenSource ended = new();

    private Task listening = Task.CompletedTask;

    // Whether the provider last said a reply's audio was playing. It says so on the control socket.
    private volatile bool speaking;

    #endregion

    #region Constants

    private const int SampleRate = 16_000;

    #endregion

    #region Public Methods

    internal static async Task<ILiveAvatar> Start(
        WebSocket socket,
        IPEndPoint local,
        string key,
        string face,
        Func<IPAddress, bool> allowCandidate,
        ILogger logger,
        CancellationToken cancellationToken,
        IceServerUri? stun = null,
        AvatarVideoLimits? limits = null)
    {
        var peer = new PeerConnection(new PeerConnectionOptions
        {
            LocalEndPoint = local,
            CandidateFilter = candidate => allowCandidate(candidate.EndPoint.Address),
            DataChannels = false,
            AudioDirection = SdpDirection.ReceiveOnly,
            VideoDirection = SdpDirection.ReceiveOnly,
            VideoCodecs =
            [
                new()
                {
                    Codec = VideoCodec.H264,
                    PayloadType = 102,
                    H264ProfileLevelId = "42e01f",
                    H264PacketizationMode = 1,
                    H264LevelAsymmetryAllowed = true,
                },
                new()
                {
                    Codec = VideoCodec.H264,
                    PayloadType = 103,
                    H264ProfileLevelId = "42001f",
                    H264PacketizationMode = 1,
                    H264LevelAsymmetryAllowed = true,
                },
                new() { Codec = VideoCodec.H264, PayloadType = 104, H264ProfileLevelId = "42e01f" },
                new() { Codec = VideoCodec.H264, PayloadType = 105, H264ProfileLevelId = "42001f" },
            ],
        });
        var avatar = new TalkingAvatarSession(socket, peer, logger, limits ?? AvatarVideoLimits.Default);
        try
        {
            var gathering = stun is null ? Task.CompletedTask : avatar.Gather(stun, allowCandidate, cancellationToken);
            await avatar.Negotiate(key, face, gathering, cancellationToken);
            avatar.listening = avatar.Listen();
            await avatar.ConnectMedia(cancellationToken);
            return avatar;
        }
        catch
        {
            await avatar.DisposeAsync();
            throw;
        }
    }

    #endregion

    #region Interface Implementations

    public async Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken)
    {
        // Twelve-byte header: float64 play time (zero queues playback), uint32 sample rate.
        var totalLength = 12 + pcm.Length;
        var packet = ArrayPool<byte>.Shared.Rent(totalLength);
        try
        {
            packet.AsSpan(0, 8).Clear();
            BinaryPrimitives.WriteUInt32LittleEndian(packet.AsSpan(8), SampleRate);
            pcm.CopyTo(packet.AsMemory(12));
            await socket.SendAsync(packet.AsMemory(0, totalLength), WebSocketMessageType.Binary, true, cancellationToken);
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(packet);
        }
    }

    public Task Interrupt(CancellationToken cancellationToken) => Send(new { type = "clear" }, cancellationToken);

    public async IAsyncEnumerable<LiveAvatarFrame> Video([EnumeratorCancellation] CancellationToken cancellationToken)
    {
        using var receiving = CancellationTokenSource.CreateLinkedTokenSource(ended.Token, cancellationToken);
        using var video = new AvatarVideo(videoLimits, () => speaking);
        await foreach (var frame in video.Read(peer, logger, receiving.Token))
        {
            yield return frame;
        }
    }

    public async ValueTask DisposeAsync()
    {
        try
        {
            if (socket.State is WebSocketState.Open or WebSocketState.CloseReceived)
            {
                using var closing = new CancellationTokenSource(TimeSpan.FromSeconds(1));
                await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, closing.Token);
            }
        }
        catch (Exception closed) when (closed is OperationCanceledException or WebSocketException or InvalidOperationException)
        {
            logger.LogDebug("Talking Avatar could not close cleanly ({Reason})", closed.GetType().Name);
        }
        finally
        {
            await ended.CancelAsync();
            socket.Dispose();
            await listening;
            await peer.DisposeAsync();
            ended.Dispose();
        }
    }

    #endregion

    #region Private Methods

    private async Task Gather(IceServerUri stun, Func<IPAddress, bool> allowCandidate, CancellationToken cancellationToken)
    {
        try
        {
            await peer.GatherServerReflexiveCandidateAsync(stun, new IceServerResolutionOptions
            {
                EndpointFilter = endpoint => allowCandidate(endpoint.Address),
                ResolveTimeout = TimeSpan.FromSeconds(1),
                GatherTimeout = TimeSpan.FromSeconds(2),
            }, cancellationToken: cancellationToken);
        }
        catch (Exception failure) when (!cancellationToken.IsCancellationRequested
            && failure is InvalidDataException or TimeoutException or IOException or SocketException)
        {
            logger.LogInformation(
                "Talking Avatar will continue without a STUN candidate ({Reason})", failure.GetType().Name);
        }
    }

    private async Task Negotiate(string key, string face, Task gathering, CancellationToken cancellationToken)
    {
        var requesting = RequestView(key, face, cancellationToken);
        await Task.WhenAll(gathering, requesting);
        var offer = await requesting;
        var viewId = offer.GetProperty("viewId").GetString();
        var sdp = offer.GetProperty("sdp").GetString();
        if (string.IsNullOrEmpty(viewId) || string.IsNullOrEmpty(sdp))
        {
            throw new IOException("Talking Avatar did not offer a video stream.");
        }

        peer.CompleteGathering();
        await Send(new { type = "view_answer", id = "answer", viewId, sdp = Answer(sdp) }, cancellationToken);
        await Expect("view_ready", cancellationToken, "answer");
    }

    private async Task<JsonElement> RequestView(string key, string face, CancellationToken cancellationToken)
    {
        await Send(new { type = "start", apiKey = key, avatar = face, output = "direct", sampleRate = SampleRate },
            cancellationToken);
        await Expect("ready", cancellationToken);
        await Send(new { type = "view", id = "offer" }, cancellationToken);
        return await Expect("view_offer", cancellationToken, "offer");
    }

    private string Answer(string offer)
    {
        try
        {
            var answer = peer.CreateAnswer(offer);
            return peer.VideoFormat is not null
                ? answer
                : throw new NotSupportedException("Talking Avatar offered an unsupported video format.");
        }
        catch (Exception failure)
        {
            logger.LogWarning("Talking Avatar video negotiation failed ({Reason})", failure.GetType().Name);
            throw;
        }
    }

    private async Task ConnectMedia(CancellationToken cancellationToken)
    {
        try
        {
            await peer.ConnectAsync(cancellationToken);
        }
        catch (Exception failure)
        {
            logger.LogWarning("Talking Avatar could not establish WebRTC media ({Reason})", failure.GetType().Name);
            throw;
        }
    }

    private async Task Listen()
    {
        try
        {
            while (await Read(ended.Token) is { } message && Type(message) is not ("error" or "republished"))
            {
                // The call plays its own audio. The speech events say when the face is saying it.
                speaking = Type(message) switch
                {
                    "speech_started" => true,
                    "speech_ended" or "cleared" => false,
                    _ => speaking,
                };
            }
        }
        catch (Exception failure) when (failure is WebSocketException or IOException or JsonException
            or InvalidOperationException or OperationCanceledException)
        {
            logger.LogDebug("Talking Avatar signaling ended ({Reason})", failure.GetType().Name);
        }
        finally
        {
            await ended.CancelAsync();
        }
    }

    private Task Send<T>(T message, CancellationToken cancellationToken) =>
        socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(message).AsMemory(),
            WebSocketMessageType.Text, true, cancellationToken).AsTask();

    private async Task<JsonElement> Expect(string type, CancellationToken cancellationToken, string? id = null)
    {
        // Speech events can arrive between answers on the control socket.
        while (await Read(cancellationToken) is { } message)
        {
            if (Type(message) == type && (id is null || Text(message, "id") == id))
            {
                return message;
            }

            if (Type(message) is "error" or "republished")
            {
                break;
            }
        }

        logger.LogWarning(
            "Talking Avatar signaling ended while waiting for {MessageType} (WebSocket close code {CloseCode})",
            type, (int?)socket.CloseStatus);
        throw new IOException("Talking Avatar ended the video setup.");
    }

    private async Task<JsonElement?> Read(CancellationToken cancellationToken)
    {
        var buffer = new byte[4096];
        using var message = new MemoryStream();
        ValueWebSocketReceiveResult chunk;
        do
        {
            chunk = await socket.ReceiveAsync(buffer.AsMemory(), cancellationToken);
            if (chunk.MessageType is WebSocketMessageType.Close)
            {
                return null;
            }

            if (chunk.MessageType is not WebSocketMessageType.Text || message.Length + chunk.Count > 128 * 1024)
            {
                throw new IOException("Talking Avatar returned an invalid control message.");
            }

            message.Write(buffer.AsSpan(0, chunk.Count));
        }
        while (!chunk.EndOfMessage);

        using var document = JsonDocument.Parse(message.GetBuffer().AsMemory(0, (int)message.Length));
        return document.RootElement.Clone();
    }

    private static string? Type(JsonElement message) => Text(message, "type");

    private static string? Text(JsonElement message, string name) =>
        message.ValueKind is JsonValueKind.Object && message.TryGetProperty(name, out var value)
            && value.ValueKind is JsonValueKind.String ? value.GetString() : null;

    #endregion
}
