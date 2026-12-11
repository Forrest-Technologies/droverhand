namespace Drover.Adapters.LiveAvatars;

/// <summary>Connects Simli signaling to the shared WebRTC transport.</summary>
internal sealed class SimliAvatar(
    ClientWebSocket wire,
    SimliPeerSocket signaling,
    PeerConnection peer,
    ILogger logger,
    AvatarVideoLimits videoLimits) : ILiveAvatar
{
    #region Private Fields

    private readonly CancellationTokenSource ended = new();

    private Task listening = Task.CompletedTask;

    // Whether Simli last said the face was talking. It says so on the signaling socket, beside the pictures.
    private volatile bool speaking;

    #endregion

    #region Public Methods

    public static async Task<ILiveAvatar> Connect(
        SimliRestClient api,
        string faceId,
        Func<IPAddress, bool> allowMediaAddress,
        ILogger logger,
        CancellationToken cancellationToken,
        AvatarVideoLimits? limits = null)
    {
        using var route = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
        await route.ConnectAsync(new IPEndPoint(new IPAddress([1, 1, 1, 1]), 53), cancellationToken);
        var bind = new IPEndPoint(((IPEndPoint)route.LocalEndPoint!).Address, 0);
        var peer = new PeerConnection(new PeerConnectionOptions
        {
            LocalEndPoint = bind,
            CandidateFilter = candidate => allowMediaAddress(candidate.EndPoint.Address),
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
            ],
        });
        string sessionToken;
        try
        {
            var session = api.StartAudioToVideoSessionComposeTokenPostAsync(
                faceId,
                handleSilence: true,
                audioInputFormat: "pcm16",
                cancellationToken: cancellationToken);
            var gathering = SimliIce.Gather(api, peer, allowMediaAddress, logger, cancellationToken);
            await Task.WhenAll(session, gathering);
            var token = await session;
            if (string.IsNullOrWhiteSpace(token.SessionToken))
            {
                throw new InvalidOperationException("Simli did not issue a session token.");
            }

            sessionToken = token.SessionToken;
        }
        catch
        {
            await peer.DisposeAsync();
            throw;
        }

        return await ConnectPeer(
            new Uri(SimliPeerSocket.DefaultBaseUrl),
            sessionToken,
            peer,
            logger,
            cancellationToken,
            limits);
    }

    internal static async Task<ILiveAvatar> ConnectPeer(
        Uri address,
        string sessionToken,
        PeerConnection peer,
        ILogger logger,
        CancellationToken cancellationToken,
        AvatarVideoLimits? limits = null)
    {
        var wire = new ClientWebSocket();
        var signaling = new SimliPeerSocket(wire);
        var avatar = new SimliAvatar(wire, signaling, peer, logger, limits ?? AvatarVideoLimits.Default);

        try
        {
            await signaling.ConnectAsync(sessionToken, enableSfu: true, uri: address, cancellationToken: cancellationToken);
            await signaling.SendOfferAsync(peer.CreateOffer(), cancellationToken);
            var ready = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            avatar.listening = avatar.Listen(ready);
            await ready.Task.WaitAsync(cancellationToken);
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

    public Task Interrupt(CancellationToken cancellationToken) => signaling.SendClearBufferAsync(cancellationToken);

    public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken) =>
        signaling.SendAudioAsync(pcm, cancellationToken);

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
        await CloseSignaling();
        await ended.CancelAsync();
        await listening;
        await using (peer)
        {
            await signaling.DisposeAsync();
        }

        ended.Dispose();
    }

    #endregion

    #region Private Methods

    private async Task CloseSignaling()
    {
        try
        {
            if (wire.State is WebSocketState.Open)
            {
                using var closing = new CancellationTokenSource(TimeSpan.FromSeconds(1));
                await wire.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, closing.Token);
            }
        }
        catch (Exception closed) when (closed is OperationCanceledException or WebSocketException
            or InvalidOperationException or IOException)
        {
            logger.LogDebug("Avatar signaling could not close cleanly ({Reason})", closed.GetType().Name);
        }
        finally
        {
            // The SDK can otherwise wait indefinitely for a close response from the remote socket.
            wire.Abort();
        }
    }

    private async Task Listen(TaskCompletionSource ready)
    {
        try
        {
            await foreach (var message in signaling.ReceiveEventsAsync(ended.Token))
            {
                if (message.Type is SimliEventType.Answer && message.Sdp is { } answer
                    && peer.State is PeerConnectionState.HaveLocalOffer)
                {
                    peer.SetRemoteAnswer(answer);
                    await peer.ConnectAsync(ended.Token);
                }
                else if (message.Type is SimliEventType.Start && peer.State is PeerConnectionState.Connected)
                {
                    ready.TrySetResult();
                }
                else if (message.Type is SimliEventType.Speak or SimliEventType.Silent)
                {
                    speaking = message.Type is SimliEventType.Speak;
                }
                else if (message.IsError || message.Type is SimliEventType.Stop
                    || message.RawText?.StartsWith("STOP ", StringComparison.OrdinalIgnoreCase) is true)
                {
                    break;
                }
            }
        }
        catch (Exception error) when (error is IOException or WebSocketException or OperationCanceledException
            or FormatException or InvalidOperationException or SocketException or ArgumentException
            or NotSupportedException or TimeoutException or CryptographicException)
        {
            logger.LogDebug("Avatar signaling stopped ({Reason})", error.GetType().Name);
            ready.TrySetException(error);
        }
        finally
        {
            ready.TrySetException(new IOException("Simli ended the signaling session."));
            await ended.CancelAsync();
        }
    }

    #endregion
}
