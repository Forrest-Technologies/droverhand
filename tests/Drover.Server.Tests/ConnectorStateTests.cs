namespace Drover.Server.Tests;

public sealed class ConnectorStateTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task Folders_agents_and_the_two_settings_are_stored()
    {
        var owner = await SeedPerson("state-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Desk Mac", platform: "macos", version: "0.9.0");

        var initialSeen = await ReadLastSeen(paired.ConnectorId);
        initialSeen.Should().NotBeNull();

        List<ConnectorFolderItem> folders =
        [
            new("site", "/Users/sam/projects/site"),
            new("docs", "/Users/sam/notes"),
        ];
        List<string> agents = ["claude-code", "codex"];

        // State updated within 20 seconds updates the fields while leaving last_seen_at throttled.
        Time.Advance(TimeSpan.FromSeconds(5));
        using (var first = await SendState(
            paired.AccessToken,
            new ConnectorStateRequest(folders, agents, "1.2.3", AllowRoutines: true, AllowShared: true)))
        {
            first.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadLastSeen(paired.ConnectorId)).Should().Be(initialSeen);

        // After 20 seconds, last_seen_at advances.
        Time.Advance(TimeSpan.FromSeconds(20));
        using (var second = await SendState(
            paired.AccessToken,
            new ConnectorStateRequest(folders, agents, "1.2.4", AllowRoutines: true, AllowShared: false)))
        {
            second.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var updatedSeen = await ReadLastSeen(paired.ConnectorId);
        updatedSeen.Should().BeAfter(initialSeen!.Value);

        using var listResponse = await client.Get($"/api/spaces/{owner.SpaceId}/connectors");
        listResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var listed = (await listResponse.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!;
        var summary = listed.Should().ContainSingle().Subject;

        summary.Id.Should().Be(paired.ConnectorId);
        summary.Version.Should().Be("1.2.4");
        summary.Folders.Should().Equal(folders);
        summary.Agents.Should().Equal(agents);
        summary.AllowRoutines.Should().BeTrue();
        summary.AllowShared.Should().BeFalse();
        summary.Connected.Should().BeTrue();

        var (allowRoutines, allowShared) = await ReadSettings(paired.ConnectorId);
        allowRoutines.Should().BeTrue();
        allowShared.Should().BeFalse();
    }

    [Fact]
    public async Task Too_many_too_long_or_control_characters_are_refused_with_400()
    {
        var owner = await SeedPerson("invalid-state-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Validated Mac");

        List<ConnectorFolderItem> seventeenFolders =
        [
            .. Enumerable.Range(1, 17).Select(index => new ConnectorFolderItem($"folder-{index}", $"/tmp/f-{index}")),
        ];
        List<string> seventeenAgents =
        [
            .. Enumerable.Range(1, 17).Select(index => $"agent-{index}"),
        ];

        ConnectorStateRequest[] badStates =
        [
            new(seventeenFolders, [], "1.0.0", false, false),
            new([], seventeenAgents, "1.0.0", false, false),
            new([new(new string('a', 65), "/tmp/ok")], [], "1.0.0", false, false),
            new([new("ok", new string('p', 1025))], [], "1.0.0", false, false),
            new([], [new string('a', 65)], "1.0.0", false, false),
            new([], [], new string('v', 65), false, false),
            new([new("bad\nname", "/tmp/ok")], [], "1.0.0", false, false),
            new([new("ok", "/tmp/bad\tpath")], [], "1.0.0", false, false),
            new([new("ok", "/tmp/bad\u0000path")], [], "1.0.0", false, false),
            new([], ["bad\ragent"], "1.0.0", false, false),
            new([], [], "1.0.0\u001b", false, false),
            new([new("   ", "/tmp/ok")], [], "1.0.0", false, false),
            new([new("ok", "   ")], [], "1.0.0", false, false),
            new([], ["   "], "1.0.0", false, false),
        ];

        foreach (var bad in badStates)
        {
            using var response = await SendState(paired.AccessToken, bad);
            response.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        }

        var (allowRoutines, allowShared) = await ReadSettings(paired.ConnectorId);
        allowRoutines.Should().BeFalse();
        allowShared.Should().BeFalse();
    }

    [Fact]
    public async Task No_spaces_route_changes_the_two_settings()
    {
        var owner = await SeedPerson("settings-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Guarded Mac");

        var (initialRoutines, initialShared) = await ReadSettings(paired.ConnectorId);
        initialRoutines.Should().BeFalse("a newly paired connector starts with allow_routines false");
        initialShared.Should().BeFalse("a newly paired connector starts with allow_shared false");

        // Verify the only /api/spaces/.../connectors routes are list, pairing, and delete.
        var connectorSpaceRoutes = Services.GetRequiredService<EndpointDataSource>().Endpoints
            .OfType<RouteEndpoint>()
            .Where(endpoint => endpoint.RoutePattern.RawText is { } raw
                && raw.Contains("/connectors", StringComparison.OrdinalIgnoreCase)
                && raw.StartsWith("/api/spaces/", StringComparison.OrdinalIgnoreCase))
            .ToList();
        connectorSpaceRoutes.Should().HaveCount(3);

        var body = new { allowRoutines = true, allowShared = true };

        using (var listGet = await SendSpaceRequest(
            client,
            HttpMethod.Get,
            $"/api/spaces/{owner.SpaceId}/connectors?allowRoutines=true&allowShared=true",
            body))
        {
            listGet.StatusCode.Should().Be(HttpStatusCode.OK);
        }

        using (var pairingPost = await client.Post(
            $"/api/spaces/{owner.SpaceId}/connectors/pairing?allowRoutines=true&allowShared=true",
            body))
        {
            pairingPost.StatusCode.Should().Be(HttpStatusCode.Created);
            var secondPairing = (await pairingPost.Content.ReadFromJsonAsync<ConnectorPairingResponse>(Token))!;

            // Pairing the newly created code with allowRoutines/allowShared in body and query still leaves both false.
            using var pairAttempt = await NewOutsideClient().PostAsJsonAsync(
                "/api/connector/pair?allowRoutines=true&allowShared=true",
                new
                {
                    code = secondPairing.Code,
                    name = "Second Mac",
                    platform = "macos",
                    version = "1.0.0",
                    allowRoutines = true,
                    allowShared = true,
                },
                Token);
            pairAttempt.StatusCode.Should().Be(HttpStatusCode.OK);
            var secondPaired = (await pairAttempt.Content.ReadFromJsonAsync<PairedSession>(Token))!;
            var (secondRoutines, secondShared) = await ReadSettings(secondPaired.ConnectorId);
            secondRoutines.Should().BeFalse();
            secondShared.Should().BeFalse();

            using var deleteRequest = await SendSpaceRequest(
                client,
                HttpMethod.Delete,
                $"/api/spaces/{owner.SpaceId}/connectors/{secondPaired.ConnectorId}?allowRoutines=true&allowShared=true",
                body);
            deleteRequest.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var (afterRoutines, afterShared) = await ReadSettings(paired.ConnectorId);
        afterRoutines.Should().BeFalse();
        afterShared.Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private async Task<HttpResponseMessage> SendSpaceRequest(
        ApiClient signedIn,
        HttpMethod method,
        string path,
        object body)
    {
        if (signedIn.Cookie("XSRF-TOKEN") is null)
        {
            (await signedIn.Get("/api/antiforgery")).EnsureSuccessStatusCode();
        }

        var http = NewOutsideClient();
        using var request = new HttpRequestMessage(method, path)
        {
            Content = JsonContent.Create(body),
        };
        request.Headers.Add("Cookie", signedIn.CookieHeader);

        if (signedIn.Cookie("XSRF-TOKEN") is { } xsrf)
        {
            request.Headers.Add("X-XSRF-TOKEN", xsrf);
        }

        return await http.SendAsync(request, Token);
    }

    private async Task<(bool AllowRoutines, bool AllowShared)> ReadSettings(Guid connectorId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT allow_routines, allow_shared FROM connectors WHERE id = @id",
            connection);
        command.Parameters.AddWithValue("id", connectorId);
        await using var reader = await command.ExecuteReaderAsync(Token);
        (await reader.ReadAsync(Token)).Should().BeTrue();
        return (reader.GetBoolean(0), reader.GetBoolean(1));
    }

    private async Task<DateTimeOffset?> ReadLastSeen(Guid connectorId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT last_seen_at FROM connectors WHERE id = @id",
            connection);
        command.Parameters.AddWithValue("id", connectorId);
        var value = await command.ExecuteScalarAsync(Token);
        return value is DateTimeOffset seen ? seen : value is DateTime utc ? new DateTimeOffset(utc, TimeSpan.Zero) : null;
    }

    #endregion
}
