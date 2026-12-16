namespace Drover.Connector;

/// <summary>
/// The connector's side of <c>/api/connector/*</c>: pairing, the refresh of its short access token, its state, and the
/// job channel. Every exchange is a request this computer makes. A 401 after one refresh means the server no longer
/// knows this computer, and ends with <see cref="ConnectorRemovedException"/>.
/// </summary>
public sealed class ConnectorApi(HttpClient http, IConnectorTokenStore store, TimeProvider time) : IDisposable
{
    #region Private Fields

    private readonly SemaphoreSlim refreshing = new(1, 1);

    private string? accessToken;

    private DateTimeOffset accessExpiresAt;

    #endregion

    #region Constants

    private const byte CellularAudio = 0;

    private const byte NormalCellularEnd = 5;

    private const byte RequestCellularDisconnect = 6;

    /// <summary>How long before its end the access token is renewed.</summary>
    public static readonly TimeSpan RefreshMargin = TimeSpan.FromMinutes(2);

    private static readonly JsonSerializerOptions json = JsonSerializerOptions.Web;

    #endregion

    #region Public Methods

    /// <summary>
    /// Pairs this computer with <paramref name="code"/> and keeps what the server returns in <paramref name="tokens"/>.
    /// Throws <see cref="ConnectorRefusedException"/> with the sentence to show when the server refuses.
    /// </summary>
    public static async Task<ConnectorCredential> Pair(
        HttpClient http,
        IConnectorTokenStore tokens,
        string code,
        string name,
        string? version,
        CancellationToken cancellationToken)
    {
        var request = new PairConnectorRequest(code.Trim().ToUpperInvariant(), name, LocalProcess.Platform, version);
        using var response = await http.PostAsJsonAsync("/api/connector/pair", request, json, cancellationToken);

        if (!response.IsSuccessStatusCode)
        {
            throw new ConnectorRefusedException(response.StatusCode switch
            {
                HttpStatusCode.Unauthorized => "That code is wrong or has run out. Add the computer again in Drover for a new one.",
                HttpStatusCode.TooManyRequests => "Too many tries. Wait a minute, then try again.",
                HttpStatusCode.BadRequest => await ProblemTitle(response, cancellationToken) ?? "The server refused to pair this computer.",
                _ => $"The server answered {(int)response.StatusCode}. Try again in a moment.",
            });
        }

        var paired = await response.Content.ReadFromJsonAsync<PairedTokens>(json, cancellationToken)
            ?? throw new ConnectorRefusedException("The server's answer was not what a pairing returns.");
        var credential = new ConnectorCredential(
            http.BaseAddress!,
            paired.RefreshToken,
            paired.ConnectorId,
            paired.ConnectorName,
            paired.AccountName,
            paired.SpaceName);
        await tokens.Save(credential, cancellationToken);
        return credential;
    }

    /// <summary>Removes this computer from the server and forgets its token, as when the person declines it here.</summary>
    public async Task RemoveSelf(CancellationToken cancellationToken)
    {
        try
        {
            using var response = await Send(() => new HttpRequestMessage(HttpMethod.Delete, "/api/connector"), cancellationToken);
        }
        finally
        {
            await store.Delete(cancellationToken);
        }
    }

    public async Task SendState(ConnectorStateRequest state, CancellationToken cancellationToken)
    {
        using var response = await Send(() => Json(HttpMethod.Put, "/api/connector/state", state), cancellationToken);

        if (!response.IsSuccessStatusCode)
        {
            throw new ConnectorRefusedException(await ProblemTitle(response, cancellationToken) ?? $"The server refused this computer's state ({(int)response.StatusCode}).");
        }
    }

    /// <summary>The next job, or null when none came within the server's wait.</summary>
    public async Task<ConnectorJobAssignment?> Claim(CancellationToken cancellationToken)
    {
        using var response = await Send(() => new HttpRequestMessage(HttpMethod.Post, "/api/connector/jobs/claim"), cancellationToken);
        return response.StatusCode is HttpStatusCode.OK
            ? await response.Content.ReadFromJsonAsync<ConnectorJobAssignment>(json, cancellationToken)
            : null;
    }

    /// <summary>True when the job should go on; false when the server cancelled it or no longer has it.</summary>
    public async Task<bool> Heartbeat(ConnectorJobAssignment job, CancellationToken cancellationToken)
    {
        using var response = await Send(
            () => Json(HttpMethod.Post, $"/api/connector/jobs/{job.Id}/heartbeat", new ConnectorJobHeartbeatRequest(job.ClaimId)),
            cancellationToken);

        if (response.StatusCode is not HttpStatusCode.OK)
        {
            return false;
        }

        var answer = await response.Content.ReadFromJsonAsync<ConnectorJobHeartbeatResponse>(json, cancellationToken);
        return answer is { Cancel: false };
    }

    /// <summary>True when the server took the output; false when the job is gone or no longer this claim's.</summary>
    public async Task<bool> Output(ConnectorJobAssignment job, string stream, string text, CancellationToken cancellationToken)
    {
        using var response = await Send(
            () => Json(HttpMethod.Post, $"/api/connector/jobs/{job.Id}/output", new ConnectorJobOutputRequest(job.ClaimId, stream, text)),
            cancellationToken);
        return response.IsSuccessStatusCode;
    }

    public async Task Result(ConnectorJobAssignment job, LocalJobOutcome outcome, CancellationToken cancellationToken)
    {
        using var response = await Send(
            () => Json(HttpMethod.Post, $"/api/connector/jobs/{job.Id}/result", new ConnectorJobResultRequest(job.ClaimId, outcome.Result, outcome.IsError, outcome.Picture)),
            cancellationToken);
    }

    /// <summary>Renews the access token with the kept refresh token, and keeps the new refresh token.</summary>
    public async Task Refresh(CancellationToken cancellationToken)
    {
        await refreshing.WaitAsync(cancellationToken);

        try
        {
            var credential = await store.Load(cancellationToken) ?? throw new ConnectorRemovedException();
            using var response = await http.PostAsJsonAsync("/api/connector/refresh", new { refreshToken = credential.RefreshToken }, json, cancellationToken);

            if (response.StatusCode is HttpStatusCode.Unauthorized)
            {
                throw new ConnectorRemovedException();
            }

            response.EnsureSuccessStatusCode();
            var tokens = await response.Content.ReadFromJsonAsync<RefreshedTokens>(json, cancellationToken)
                ?? throw new ConnectorRefusedException("The server's answer was not what a refresh returns.");
            accessToken = tokens.AccessToken;
            accessExpiresAt = time.GetUtcNow().AddSeconds(tokens.ExpiresIn);
            await store.Save(credential with { RefreshToken = tokens.RefreshToken }, cancellationToken);
        }
        finally
        {
            refreshing.Release();
        }
    }

    public Task<CellularOffer?> GetCellularOffer(CancellationToken cancellationToken) =>
        FetchCellular(() => new HttpRequestMessage(HttpMethod.Get, "/api/connector/cellular/v1/offer"), cancellationToken);

    public Task<CellularOffer?> PollCellular(
        string build,
        string session,
        CancellationToken cancellationToken,
        bool? askBeforeContinuing = null,
        bool? announceAsAi = null) =>
        FetchCellular(
            () => Json(HttpMethod.Post, "/api/connector/cellular/v1/poll",
                new { build, session, wait = true, announceAsAi, askBeforeContinuing }),
            cancellationToken);

    private async Task<CellularOffer?> FetchCellular(Func<HttpRequestMessage> request, CancellationToken cancellationToken)
    {
        if (http.BaseAddress?.Scheme != Uri.UriSchemeHttps)
        {
            return null;
        }

        using var response = await Send(request, cancellationToken);
        if (response.StatusCode is HttpStatusCode.NotFound or HttpStatusCode.NoContent)
        {
            return null;
        }

        response.EnsureSuccessStatusCode();
        await response.Content.LoadIntoBufferAsync(4096, cancellationToken);
        return await response.Content.ReadFromJsonAsync<CellularOffer>(json, cancellationToken);
    }

    public async Task RunCellular(
        CellularOffer offer,
        Stream device,
        CancellationToken cancellationToken,
        bool askBeforeContinuing = true,
        bool announceAsAi = true)
    {
        if (http.BaseAddress is not { Scheme: "https" } origin || accessToken is null
            || time.GetUtcNow() >= offer.ExpiresAt || time.GetUtcNow() >= accessExpiresAt
            || await store.Load(cancellationToken) is not { } current || current.ConnectorId != offer.ConnectorId
            || current.Origin != origin)
        {
            throw new ConnectorRefusedException("The phone authorization expired. Check the pairing and request a new call.");
        }

        using var socket = new ClientWebSocket();
        socket.Options.SetRequestHeader("Authorization", $"Bearer {accessToken}");
        socket.Options.KeepAliveInterval = TimeSpan.FromSeconds(2);
        socket.Options.KeepAliveTimeout = TimeSpan.FromSeconds(4);
        using var transport = new HttpMessageInvoker(ConnectorHttp.Handler());
        if (offer.FromBot)
        {
            socket.Options.SetRequestHeader("Drover-Prior-Consent", askBeforeContinuing ? "ask" : "confirmed");
        }

        socket.Options.SetRequestHeader("Drover-Announce-As-Ai", announceAsAi ? "on" : "off");

        var route = offer.FromBot ? "/api/connector/cellular/v1/call" : "/api/connector/cellular/v1/media";
        var uri = new UriBuilder(origin) { Scheme = "wss", Path = route }.Uri;
        using var setup = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        setup.CancelAfter(TimeSpan.FromSeconds(10));
        await socket.ConnectAsync(uri, transport, setup.Token);
        await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, json), WebSocketMessageType.Text, true, setup.Token);
        await Expect(socket, 2, setup.Token);
        await device.WriteAsync(new byte[] { 2 }, setup.Token);
        setup.CancelAfter(TimeSpan.FromSeconds(60));
        var active = new byte[1];
        var connected = Expect(socket, 4, setup.Token);
        var answered = device.ReadExactlyAsync(active, setup.Token).AsTask();
        if (await Task.WhenAny(connected, answered) == connected)
        {
            await connected;
            throw new InvalidDataException("The server opened media before the call was active.");
        }

        await answered;
        if (active[0] != 3)
        {
            throw new InvalidDataException("The cellular call never became active.");
        }

        setup.CancelAfter(TimeSpan.FromSeconds(12));
        await socket.SendAsync(active, WebSocketMessageType.Binary, true, setup.Token);
        await connected;
        await device.WriteAsync(new byte[] { 4 }, setup.Token);
        await RunCellularMedia(socket, device, cancellationToken);
    }

    internal static async Task RunCellularMedia(WebSocket socket, Stream device, CancellationToken cancellationToken)
    {
        using var running = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var input = FromPhone(socket, device, running.Token);
        var output = ToPhone(socket, device, running.Token);
        var first = await Task.WhenAny(input, output);
        var normalEnd = false;
        try
        {
            normalEnd = ReferenceEquals(first, input) && await input;
            if (normalEnd)
            {
                return;
            }

            await first;
            throw new IOException("The cellular media stream ended without a verified hangup.");
        }
        finally
        {
            await running.CancelAsync();
            if (!normalEnd)
            {
                socket.Abort();
            }

            var other = ReferenceEquals(first, input) ? output : input;
            _ = await SettleCellularPump(other);
        }
    }

    private static async Task Expect(WebSocket socket, byte expected, CancellationToken cancellationToken)
    {
        var data = new byte[1];
        var result = await socket.ReceiveAsync(data.AsMemory(), cancellationToken);
        if (!result.EndOfMessage || result.Count != 1 || result.MessageType != WebSocketMessageType.Binary || data[0] != expected)
        {
            throw new InvalidDataException("The cellular session was refused.");
        }
    }

    private static async Task<bool> FromPhone(WebSocket socket, Stream device, CancellationToken cancellationToken)
    {
        var frame = new byte[960];
        while (true)
        {
            if (await ReadCellularDeviceRecord(device, frame, cancellationToken) is CellularDeviceRecord.NormalEnd)
            {
                using var closing = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
                closing.CancelAfter(TimeSpan.FromSeconds(1));
                await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, closing.Token);
                return true;
            }

            await socket.SendAsync(frame, WebSocketMessageType.Binary, true, cancellationToken);
        }
    }

    internal static async Task<CellularDeviceRecord> ReadCellularDeviceRecord(
        Stream device,
        Memory<byte> frame,
        CancellationToken cancellationToken)
    {
        var type = new byte[1];
        var count = await device.ReadAtLeastAsync(type, type.Length, throwOnEndOfStream: false, cancellationToken);
        if (count == 0)
        {
            throw new IOException("The phone media stream ended without a verified hangup.");
        }

        if (type[0] == NormalCellularEnd)
        {
            return CellularDeviceRecord.NormalEnd;
        }

        if (type[0] != CellularAudio)
        {
            throw new InvalidDataException("The phone sent an invalid cellular media record.");
        }

        await device.ReadExactlyAsync(frame, cancellationToken);
        return CellularDeviceRecord.Audio;
    }

    private static async Task<Exception?> SettleCellularPump(Task pump)
    {
        try
        {
            await pump;
            return null;
        }
        catch (Exception problem)
        {
            return problem;
        }
    }

    private static async Task ToPhone(WebSocket socket, Stream device, CancellationToken cancellationToken)
    {
        var frame = new byte[961];
        while (true)
        {
            var received = await socket.ReceiveAsync(frame.AsMemory(1), cancellationToken);
            if (!received.EndOfMessage || received.MessageType != WebSocketMessageType.Binary)
            {
                throw new InvalidDataException("Unexpected cellular media.");
            }

            if (received.Count == 1 && frame[1] is 1 or RequestCellularDisconnect)
            {
                await device.WriteAsync(frame.AsMemory(1, 1), cancellationToken);
                if (frame[1] == RequestCellularDisconnect)
                {
                    // FromPhone owns the terminal record and WebSocket close.
                    await Task.Delay(TimeSpan.FromSeconds(5), cancellationToken);
                    throw new TimeoutException("The phone did not confirm disconnection.");
                }
            }
            else if (received.Count == 960)
            {
                await device.WriteAsync(frame, cancellationToken);
            }
            else
            {
                throw new InvalidDataException("Invalid cellular frame length.");
            }
        }
    }

    public void Dispose() => refreshing.Dispose();

    #endregion

    #region Private Methods

    /// <summary>
    /// Sends a request with a current access token, renewing it first when it is near its end. A 401 renews once and
    /// tries again; a second 401, or a refused refresh, means this computer was removed.
    /// </summary>
    private async Task<HttpResponseMessage> Send(Func<HttpRequestMessage> build, CancellationToken cancellationToken)
    {
        if (accessToken is null || time.GetUtcNow() >= accessExpiresAt - RefreshMargin)
        {
            await Refresh(cancellationToken);
        }

        for (var attempt = 0; ; attempt++)
        {
            var request = build();
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", accessToken);
            var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken);

            if (response.StatusCode is not HttpStatusCode.Unauthorized)
            {
                return response;
            }

            response.Dispose();

            if (attempt > 0)
            {
                throw new ConnectorRemovedException();
            }

            await Refresh(cancellationToken);
        }
    }

    private static HttpRequestMessage Json<T>(HttpMethod method, string path, T body) =>
        new(method, path) { Content = JsonContent.Create(body, options: json) };

    private static async Task<string?> ProblemTitle(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.Content.Headers.ContentType?.MediaType is not ("application/problem+json" or "application/json"))
        {
            return null;
        }

        using var document = await JsonDocument.ParseAsync(await response.Content.ReadAsStreamAsync(cancellationToken), cancellationToken: cancellationToken);
        return document.RootElement.TryGetProperty("title", out var title) ? title.GetString() : null;
    }

    #endregion

    #region Nested Types

    private sealed record PairedTokens(
        string AccessToken,
        long ExpiresIn,
        string RefreshToken,
        Guid ConnectorId,
        string ConnectorName,
        string AccountName,
        string SpaceName)
    {
        public override string ToString() => nameof(PairedTokens);
    }

    private sealed record RefreshedTokens(string AccessToken, long ExpiresIn, string RefreshToken)
    {
        public override string ToString() => nameof(RefreshedTokens);
    }

    #endregion
}


internal enum CellularDeviceRecord
{
    Audio,
    NormalEnd,
}
