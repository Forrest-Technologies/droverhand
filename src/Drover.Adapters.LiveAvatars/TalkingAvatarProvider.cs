namespace Drover.Adapters.LiveAvatars;

public sealed class TalkingAvatarProvider(IHttpClientFactory clients, ILogger<TalkingAvatarProvider> logger)
{
    #region Private Fields

    private static readonly Uri account = new("https://backend.talking-avatar.dev/api/talking-avatar/account");

    private static readonly Uri realtime = new("wss://api.talking-avatar.dev");

    private static readonly IceServerUri stun = IceServerUri.Parse("stun:stun.l.google.com:19302");

    #endregion

    #region Constants

    public const string HttpClientName = "TalkingAvatar";

    #endregion

    #region Public Methods

    public async Task<string?> CheckKey(string key, CancellationToken cancellationToken)
    {
        using var http = clients.CreateClient(HttpClientName);
        using var request = new HttpRequestMessage(HttpMethod.Get, account);
        request.Headers.Authorization = new("Bearer", key);
        request.Headers.Add("API-Version", "1");

        try
        {
            using var response = await http.SendAsync(request, cancellationToken);
            if (response.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
            {
                return "Talking Avatar rejected the API key. Check it in your Talking Avatar account.";
            }

            response.EnsureSuccessStatusCode();
            return null;
        }
        catch (Exception problem) when (!cancellationToken.IsCancellationRequested
            && problem is HttpRequestException or OperationCanceledException or IOException)
        {
            logger.LogWarning("Talking Avatar account verification failed ({Reason})", problem.GetType().Name);
            return "Talking Avatar could not verify the key. Try again.";
        }
    }

    public async Task<ILiveAvatar> Open(
        string key,
        string face,
        Func<IPAddress, bool> allowCandidate,
        CancellationToken cancellationToken,
        AvatarVideoLimits? limits = null)
    {
        using var route = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
        await route.ConnectAsync(new IPEndPoint(new IPAddress([1, 1, 1, 1]), 53), cancellationToken);

        var socket = new ClientWebSocket();
        try
        {
            await socket.ConnectAsync(realtime, cancellationToken);
            var local = new IPEndPoint(((IPEndPoint)route.LocalEndPoint!).Address, 0);
            return await TalkingAvatarSession.Start(
                socket,
                local,
                key,
                face,
                allowCandidate,
                logger,
                cancellationToken,
                stun,
                limits);
        }
        catch
        {
            socket.Dispose();
            throw;
        }
    }

    #endregion
}
