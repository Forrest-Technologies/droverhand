namespace Drover.Server.Tests;

public sealed class ConnectorSecretTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Private Fields

    private static readonly JsonSerializerOptions webJson = new(JsonSerializerDefaults.Web);

    #endregion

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

        // Run one connector job to completion through claim, heartbeat, output, and result.
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);
        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();
        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo secret-check"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(5), Token);

        var jobClient = NewConnectorClient(refreshed.AccessToken);
        ConnectorJobAssignment assignment;

        using (var claimResponse = await jobClient.PostAsync("/api/connector/jobs/claim", content: null, Token))
        {
            claimResponse.StatusCode.Should().Be(HttpStatusCode.OK);
            var claimBody = await claimResponse.Content.ReadAsStringAsync(Token);
            observedResponses.Add(claimBody);
            assignment = JsonSerializer.Deserialize<ConnectorJobAssignment>(claimBody, webJson)!;
        }

        using (var heartbeatResponse = await jobClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/heartbeat",
            new ConnectorJobHeartbeatRequest(assignment.ClaimId),
            Token))
        {
            heartbeatResponse.StatusCode.Should().Be(HttpStatusCode.OK);
            observedResponses.Add(await heartbeatResponse.Content.ReadAsStringAsync(Token));
        }

        using (var outputResponse = await jobClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/output",
            new ConnectorJobOutputRequest(assignment.ClaimId, ToolOutputChunk.Stdout, "ok\n"),
            Token))
        {
            outputResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
            observedResponses.Add(await outputResponse.Content.ReadAsStringAsync(Token));
        }

        using (var resultResponse = await jobClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/result",
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            Token))
        {
            resultResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
            observedResponses.Add(await resultResponse.Content.ReadAsStringAsync(Token));
        }

        await runTask.WaitAsync(TimeSpan.FromSeconds(5), Token);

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
