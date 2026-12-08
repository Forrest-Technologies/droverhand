namespace Drover.Server.Tests.Support;

/// <summary>
/// Shared helpers for connector server tests: signing in, creating pairing codes, exchanging them through
/// <c>POST /api/connector/pair</c>, and sending authenticated connector requests without antiforgery tokens.
/// </summary>
public abstract class ConnectorTestBase(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Protected Methods

    protected async Task<ApiClient> SignIn(string email, string password, string? remoteIp = null)
    {
        var client = NewClient(remoteIp);
        var response = await client.SignIn(email, password);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return client;
    }

    protected async Task<ConnectorPairingResponse> CreatePairingCode(ApiClient member, Guid spaceId)
    {
        using var response = await member.Post($"/api/spaces/{spaceId}/connectors/pairing");
        response.StatusCode.Should().Be(HttpStatusCode.Created);
        return (await response.Content.ReadFromJsonAsync<ConnectorPairingResponse>(Token))!;
    }

    protected async Task<PairedSession> PairConnector(
        ApiClient member,
        Guid spaceId,
        string name = "Sam's laptop",
        string platform = "macos",
        string? version = "1.0.0")
    {
        var pairing = await CreatePairingCode(member, spaceId);
        return await PairWithCode(pairing.Code, name, platform, version);
    }

    protected async Task<PairedSession> PairWithCode(
        string code,
        string name = "Sam's laptop",
        string platform = "macos",
        string? version = "1.0.0")
    {
        using var response = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(code, name, platform, version),
            Token);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        var session = (await response.Content.ReadFromJsonAsync<PairedSession>(Token))!;
        return session with { Code = code };
    }

    protected HttpClient NewConnectorClient(string accessToken)
    {
        var client = NewOutsideClient();
        client.DefaultRequestHeaders.Authorization = new("Bearer", accessToken);
        return client;
    }

    protected Task<HttpResponseMessage> SendState(
        string accessToken,
        ConnectorStateRequest state)
    {
        var client = NewConnectorClient(accessToken);
        return client.PutAsJsonAsync("/api/connector/state", state, Token);
    }

    protected Task<HttpResponseMessage> SendRefresh(string refreshToken) =>
        NewOutsideClient().PostAsJsonAsync("/api/connector/refresh", new { refreshToken }, Token);

    protected async Task<BearerTokens> ReadTokens(HttpResponseMessage response)
    {
        using (response)
        {
            response.EnsureSuccessStatusCode();
            return (await response.Content.ReadFromJsonAsync<BearerTokens>(Token))!;
        }
    }

    #endregion

    #region Nested Types

    protected sealed record BearerTokens(string AccessToken, string RefreshToken)
    {
        public override string ToString() => nameof(BearerTokens);
    }

    protected sealed record PairedSession(
        string AccessToken,
        string RefreshToken,
        Guid ConnectorId,
        string ConnectorName,
        string AccountName,
        string SpaceName)
    {
        public string Code { get; init; } = string.Empty;

        public override string ToString() => nameof(PairedSession);
    }

    #endregion
}
