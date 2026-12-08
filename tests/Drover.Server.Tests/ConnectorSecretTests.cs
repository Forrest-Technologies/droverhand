namespace Drover.Server.Tests;

public sealed class ConnectorSecretTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task No_log_event_or_response_holds_the_code_or_a_token()
    {
        var owner = await SeedPerson("secret-owner");
        var client = await SignIn(owner.Email, owner.Password);

        var pairing = await CreatePairingCode(client, owner.SpaceId);
        var normalizedCode = pairing.Code.Replace("-", string.Empty, StringComparison.Ordinal);

        var paired = await PairWithCode(pairing.Code, name: "Secret Laptop", platform: "macos", version: "1.0.0");
        var refreshed = await ReadTokens(await SendRefresh(paired.RefreshToken));

        List<string> observedResponses = [];

        using (var stateResponse = await SendState(
            refreshed.AccessToken,
            new ConnectorStateRequest(
                [new("project", "/Users/sam/project")],
                ["claude-code"],
                "1.0.1",
                AllowRoutines: true,
                AllowShared: false)))
        {
            stateResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
            observedResponses.Add(await stateResponse.Content.ReadAsStringAsync(Token));
        }

        using (var listResponse = await client.Get($"/api/spaces/{owner.SpaceId}/connectors"))
        {
            listResponse.StatusCode.Should().Be(HttpStatusCode.OK);
            observedResponses.Add(await listResponse.Content.ReadAsStringAsync(Token));
        }

        // Failed pair and refresh attempts must also keep codes and tokens out of logs and error bodies.
        using (var wrongPair = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Retry", "macos", "1.0.0"),
            Token))
        {
            wrongPair.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
            observedResponses.Add(await wrongPair.Content.ReadAsStringAsync(Token));
        }

        using (var wrongRefresh = await SendRefresh(refreshed.AccessToken))
        {
            wrongRefresh.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
            observedResponses.Add(await wrongRefresh.Content.ReadAsStringAsync(Token));
        }

        using (var deleteResponse = await NewConnectorClient(refreshed.AccessToken).DeleteAsync("/api/connector", Token))
        {
            deleteResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
            observedResponses.Add(await deleteResponse.Content.ReadAsStringAsync(Token));
        }

        string[] secrets =
        [
            pairing.Code,
            normalizedCode,
            paired.AccessToken,
            paired.RefreshToken,
            refreshed.AccessToken,
            refreshed.RefreshToken,
        ];

        var logs = Logs.AllText();

        foreach (var secret in secrets)
        {
            logs.Should().NotContain(secret, "no captured log line may hold a pairing code or bearer token");
        }

        foreach (var body in observedResponses)
        {
            foreach (var secret in secrets)
            {
                body.Should().NotContain(secret, "no response body outside pairing/pair/refresh may hold a code or token");
            }
        }

        // Check every audit_log row, run_events payload, and tool_calls row in PostgreSQL.
        // Layer 1b has no job channel or local.* tools yet (those land in layers 1c and 1d); we still scan all three
        // tables here and layers 1c/1d extend this test to run a job to completion.
        await AssertTableContainsNoSecret("SELECT data::text FROM audit_log", secrets);
        await AssertTableContainsNoSecret("SELECT data::text FROM run_events", secrets);
        await AssertTableContainsNoSecret("SELECT arguments::text || ' ' || coalesce(result::text, '') FROM tool_calls", secrets);
    }

    #endregion

    #region Private Methods

    private async Task AssertTableContainsNoSecret(string sql, string[] secrets)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(sql, connection);
        await using var reader = await command.ExecuteReaderAsync(Token);

        while (await reader.ReadAsync(Token))
        {
            var text = await reader.IsDBNullAsync(0, Token) ? string.Empty : reader.GetString(0);

            foreach (var secret in secrets)
            {
                text.Should().NotContain(secret);
            }
        }
    }

    #endregion
}
