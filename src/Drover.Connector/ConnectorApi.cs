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
