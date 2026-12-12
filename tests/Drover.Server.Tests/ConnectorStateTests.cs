namespace Drover.Server.Tests;

public sealed class ConnectorStateTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_browser_offers_only_tabs_and_can_withdraw_them_immediately()
    {
        var owner = await SeedPerson("browser-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var browser = await PairConnector(client, owner.SpaceId, name: "Sample browser", platform: "chromium");
        var desktop = await PairConnector(client, owner.SpaceId, name: "Sample computer");
        var state = new ConnectorStateRequest([], [], "1.0", false, false, BrowserEnabled: true);

        (await ReadLastSeen(browser.ConnectorId)).Should().BeNull();
        using var enabled = await SendState(browser.AccessToken, state);
        enabled.StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await ReadLastSeen(browser.ConnectorId)).Should().NotBeNull();

        using var wrongPlatform = await SendState(desktop.AccessToken, state);
        wrongPlatform.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        using var screen = await SendState(browser.AccessToken, state with { Screen = new(800, 600, "linux") });
        screen.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        using var shared = await SendState(browser.AccessToken, state with { AllowShared = true });
        shared.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        using var folders = await SendState(browser.AccessToken, state with { Folders = [new("Sample", "/tmp")] });
        folders.StatusCode.Should().Be(HttpStatusCode.BadRequest);

        using var paused = await SendState(browser.AccessToken, state with { BrowserEnabled = false });
        paused.StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await ReadLastSeen(browser.ConnectorId)).Should().BeNull();
        using var resumed = await SendState(browser.AccessToken, state);
        resumed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await ReadLastSeen(browser.ConnectorId)).Should().NotBeNull();
    }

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
    public async Task A_phone_reports_its_screen_as_android_and_its_person_sees_it_listed()
    {
        var owner = await SeedPerson("phone-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Sample phone", platform: "android");

        using (var stored = await SendState(paired.AccessToken, StateWith(new(1080, 2400, "android"))))
        {
            stored.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().Be(new ConnectorScreenItem(1080, 2400, "android"));

        using var listed = await client.Get($"/api/spaces/{owner.SpaceId}/connectors");
        listed.StatusCode.Should().Be(HttpStatusCode.OK);
        (await listed.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!
            .Should().ContainSingle().Which.Screen.Should().Be(new ConnectorScreenItem(1080, 2400, "android"));

        using (var off = await SendState(paired.AccessToken, StateWith(null)))
        {
            off.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        using var cleared = await client.Get($"/api/spaces/{owner.SpaceId}/connectors");
        (await cleared.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!
            .Should().ContainSingle().Which.Screen.Should().BeNull();
    }

    [Fact]
    public async Task Screen_is_stored_and_cleared()
    {
        var owner = await SeedPerson("screen-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Screen Mac");

        (await ReadScreen(paired.ConnectorId)).Should().BeNull("a newly paired connector offers no screen");

        using (var stored = await SendState(paired.AccessToken, StateWith(new(2560, 1440, "macos"))))
        {
            stored.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().Be(new ConnectorScreenItem(2560, 1440, "macos"));

        using (var replaced = await SendState(paired.AccessToken, StateWith(new(16384, 1, "linux"))))
        {
            replaced.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().Be(new ConnectorScreenItem(16384, 1, "linux"));

        ConnectorScreenItem[] badScreens =
        [
            new(0, 1080, "windows"),
            new(1920, 0, "windows"),
            new(-1, 1080, "windows"),
            new(16385, 1080, "windows"),
            new(1920, 16385, "windows"),
            new(1920, 1080, "ios"),
            new(1920, 1080, "Android"),
            new(1920, 1080, "Windows"),
            new(1920, 1080, ""),
            new(1920, 1080, null!),
        ];

        foreach (var bad in badScreens)
        {
            using var refused = await SendState(paired.AccessToken, StateWith(bad));
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, $"{bad} is not a screen");
        }

        (await ReadScreen(paired.ConnectorId)).Should().Be(
            new ConnectorScreenItem(16384, 1, "linux"),
            "a refused state changes nothing");

        using (var cleared = await SendState(paired.AccessToken, StateWith(null)))
        {
            cleared.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().BeNull();

        using (var storedAgain = await SendState(paired.AccessToken, StateWith(new(1920, 1080, "windows"))))
        {
            storedAgain.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().Be(new ConnectorScreenItem(1920, 1080, "windows"));

        // A connector that does not know about screens sends no screen member at all, which also clears it.
        using (var withoutMember = await NewConnectorClient(paired.AccessToken).PutAsJsonAsync(
            "/api/connector/state",
            new { folders = Array.Empty<object>(), agents = Array.Empty<string>(), version = "1.0.0", allowRoutines = false, allowShared = false },
            Token))
        {
            withoutMember.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadScreen(paired.ConnectorId)).Should().BeNull();
    }

    [Fact]
    public async Task Turning_the_screen_off_deletes_its_screen_approvals_and_keeps_its_folder_approvals()
    {
        var owner = await SeedPerson("screen-off-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var laptop = await PairConnector(client, owner.SpaceId, name: "Laptop");
        var desktop = await PairConnector(client, owner.SpaceId, name: "Desktop");

        foreach (var paired in new[] { laptop, desktop })
        {
            using var offered = await SendState(paired.AccessToken, StateWith(new(2560, 1440, "macos")));
            offered.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        await SeedApprovals(owner.SpaceId, owner.UserId, laptop.ConnectorId);
        await SeedApprovals(owner.SpaceId, owner.UserId, desktop.ConnectorId);

        using (var resized = await SendState(laptop.AccessToken, StateWith(new(1920, 1080, "macos"))))
        {
            resized.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadApprovalScopes(laptop.ConnectorId)).Should().Equal(["folder", "screen"], "a screen that is still offered keeps its approvals");

        using (var turnedOff = await SendState(laptop.AccessToken, StateWith(null)))
        {
            turnedOff.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadApprovalScopes(laptop.ConnectorId)).Should().Equal(["folder"], "the folders stay");
        (await ReadApprovalScopes(desktop.ConnectorId)).Should().Equal(["folder", "screen"], "another computer's screen is still on");

        using (var turnedOn = await SendState(laptop.AccessToken, StateWith(new(1920, 1080, "macos"))))
        {
            turnedOn.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await ReadApprovalScopes(laptop.ConnectorId)).Should().Equal(["folder"], "turning the screen on again asks again");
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

        // Every space connector route must be accounted for below, including read-only previews.
        var connectorSpaceRoutes = Services.GetRequiredService<EndpointDataSource>().Endpoints
            .OfType<RouteEndpoint>()
            .Where(endpoint => endpoint.RoutePattern.RawText is { } raw
                && raw.Contains("/connectors", StringComparison.OrdinalIgnoreCase)
                && raw.StartsWith("/api/spaces/", StringComparison.OrdinalIgnoreCase))
            .Select(endpoint => (endpoint.RoutePattern.RawText, endpoint.Metadata.GetMetadata<HttpMethodMetadata>()!.HttpMethods.Single()));
        const string Root = "/api/spaces/{spaceId:guid}/connectors";
        (string Route, string Method)[] expectedRoutes =
        [
            (Root + "/", "GET"),
            (Root + "/screens/{callId:guid}", "GET"),
            (Root + "/pairing", "POST"),
            (Root + "/{connectorId:guid}", "DELETE"),
            (Root + "/{connectorId:guid}/bots", "PUT"),
        ];
        connectorSpaceRoutes.Should().BeEquivalentTo(expectedRoutes);

        var body = new { allowRoutines = true, allowShared = true };

        using (var listGet = await SendSpaceRequest(
            client,
            HttpMethod.Get,
            $"/api/spaces/{owner.SpaceId}/connectors?allowRoutines=true&allowShared=true",
            body))
        {
            listGet.StatusCode.Should().Be(HttpStatusCode.OK);
        }

        using (var preview = await SendSpaceRequest(
            client,
            HttpMethod.Get,
            $"/api/spaces/{owner.SpaceId}/connectors/screens/{Guid.NewGuid()}?allowRoutines=true&allowShared=true",
            body))
        {
            preview.StatusCode.Should().Be(HttpStatusCode.NotFound);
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

        using (var botsPut = await SendSpaceRequest(
            client,
            HttpMethod.Put,
            $"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots?allowRoutines=true&allowShared=true",
            new { onlyChosenBots = false, botIds = Array.Empty<Guid>(), allowRoutines = true, allowShared = true }))
        {
            botsPut.StatusCode.Should().Be(HttpStatusCode.OK);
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

    /// <summary>One conversation's approval of the computer's folders and of its screen, as its person's two answers leave them.</summary>
    private async Task SeedApprovals(Guid spaceId, Guid userId, Guid connectorId)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var connectors = provider.GetRequiredService<ConnectorRepository>();
        var threadId = Guid.CreateVersion7();
        var botId = Guid.CreateVersion7();

        foreach (var approvalScope in Enum.GetValues<ConnectorApprovalScope>())
        {
            connectors.AddApproval(new ConnectorThreadApproval
            {
                AudienceUserId = userId,
                ConnectorId = connectorId,
                ThreadId = threadId,
                BotId = botId,
                Scope = approvalScope,
                ApprovedBy = userId,
            });
        }

        await work.Commit(Token);
    }

    private async Task<List<string>> ReadApprovalScopes(Guid connectorId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT scope FROM connector_thread_approvals WHERE connector_id = @id ORDER BY scope",
            connection);
        command.Parameters.AddWithValue("id", connectorId);
        await using var reader = await command.ExecuteReaderAsync(Token);
        List<string> scopes = [];

        while (await reader.ReadAsync(Token))
        {
            scopes.Add(reader.GetString(0));
        }

        return scopes;
    }

    private static ConnectorStateRequest StateWith(ConnectorScreenItem? screen) =>
        new([], [], "1.0.0", AllowRoutines: false, AllowShared: false, screen);

    private async Task<ConnectorScreenItem?> ReadScreen(Guid connectorId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT screen::text FROM connectors WHERE id = @id",
            connection);
        command.Parameters.AddWithValue("id", connectorId);

        return await command.ExecuteScalarAsync(Token) is string json
            ? JsonSerializer.Deserialize<ConnectorScreenItem>(json, JsonSerializerOptions.Web)
            : null;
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
