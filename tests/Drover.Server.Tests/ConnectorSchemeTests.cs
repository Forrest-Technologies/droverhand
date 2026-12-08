namespace Drover.Server.Tests;

public sealed class ConnectorSchemeTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_connector_token_gets_401_on_every_spaces_route()
    {
        var owner = await SeedPerson("scheme-spaces");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId);

        var endpoints = Services.GetRequiredService<EndpointDataSource>().Endpoints
            .OfType<RouteEndpoint>()
            .Where(endpoint => endpoint.RoutePattern.RawText is { } raw
                && raw.StartsWith("/api/spaces/", StringComparison.OrdinalIgnoreCase))
            .ToList();

        endpoints.Should().NotBeEmpty();

        var connectorClient = NewConnectorClient(paired.AccessToken);
        var checkedRoutes = 0;

        foreach (var endpoint in endpoints)
        {
            var raw = endpoint.RoutePattern.RawText!;
            var path = MaterializeRoute(raw, owner.SpaceId);
            var methods = endpoint.Metadata.GetMetadata<HttpMethodMetadata>()?.HttpMethods;
            var verbs = methods is { Count: > 0 } ? methods : ["GET"];

            foreach (var verb in verbs)
            {
                using var request = new HttpRequestMessage(new HttpMethod(verb), path);

                if (verb is "POST" or "PUT" or "PATCH")
                {
                    request.Content = JsonContent.Create(new { });
                }

                using var response = await connectorClient.SendAsync(request, Token);
                var body = await response.Content.ReadAsStringAsync(Token);
                response.StatusCode.Should().Be(
                    HttpStatusCode.Unauthorized,
                    $"a connector token must be rejected with 401 on {verb} {raw} (path={path}, body={body})");
                checkedRoutes++;
            }
        }

        checkedRoutes.Should().BeGreaterThan(20);
    }

    [Fact]
    public async Task A_native_token_and_a_cookie_get_401_on_every_connector_route()
    {
        var owner = await SeedPerson("scheme-connector");
        var cookieClient = await SignIn(owner.Email, owner.Password);
        var nativeTokens = await ReadTokens(await cookieClient.Post("/api/native/session"));

        var endpoints = Services.GetRequiredService<EndpointDataSource>().Endpoints
            .OfType<RouteEndpoint>()
            .Where(endpoint => endpoint.RoutePattern.RawText is { } raw
                && raw.StartsWith("/api/connector", StringComparison.OrdinalIgnoreCase)
                && !raw.Equals("/api/connector/pair", StringComparison.OrdinalIgnoreCase)
                && !raw.Equals("/api/connector/refresh", StringComparison.OrdinalIgnoreCase))
            .ToList();

        endpoints.Should().HaveCountGreaterThanOrEqualTo(
            6,
            "PUT /api/connector/state, DELETE /api/connector, and the four /api/connector/jobs/* routes must exist");

        var nativeClient = NewOutsideClient();
        nativeClient.DefaultRequestHeaders.Authorization = new("Bearer", nativeTokens.AccessToken);

        foreach (var endpoint in endpoints)
        {
            var raw = endpoint.RoutePattern.RawText!;
            var path = MaterializeRoute(raw, owner.SpaceId);
            var methods = endpoint.Metadata.GetMetadata<HttpMethodMetadata>()?.HttpMethods;
            var verbs = methods is { Count: > 0 } ? methods : ["GET"];

            foreach (var verb in verbs)
            {
                var method = new HttpMethod(verb);

                using var nativeRequest = new HttpRequestMessage(method, path);

                if (verb is "POST" or "PUT" or "PATCH")
                {
                    nativeRequest.Content = JsonContent.Create(new { });
                }

                using var nativeResponse = await nativeClient.SendAsync(nativeRequest, Token);
                var nativeBody = await nativeResponse.Content.ReadAsStringAsync(Token);
                nativeResponse.StatusCode.Should().Be(
                    HttpStatusCode.Unauthorized,
                    $"a NativeBearer token must get 401 on {verb} {raw} (path={path}, body={nativeBody})");

                using var cookieResponse = await SendWithCookie(cookieClient, method, path);
                cookieResponse.StatusCode.Should().Be(
                    HttpStatusCode.Unauthorized,
                    $"a session cookie must get 401 on {verb} {raw}");
            }
        }
    }

    [Fact]
    public async Task A_refresh_token_of_one_scheme_fails_at_the_others_refresh()
    {
        var owner = await SeedPerson("scheme-refresh");
        var client = await SignIn(owner.Email, owner.Password);
        var nativeTokens = await ReadTokens(await client.Post("/api/native/session"));
        var paired = await PairConnector(client, owner.SpaceId);

        using var connectorAtNative = await NewOutsideClient().PostAsJsonAsync(
            "/api/native/refresh",
            new { refreshToken = paired.RefreshToken },
            Token);
        using var nativeAtConnector = await SendRefresh(nativeTokens.RefreshToken);

        connectorAtNative.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nativeAtConnector.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task Connector_posts_need_no_antiforgery_token()
    {
        var owner = await SeedPerson("no-xsrf-owner");
        var browser = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(browser, owner.SpaceId);

        // Plain client with zero cookies and zero X-XSRF-TOKEN headers exercises every connector route.
        var plain = NewOutsideClient();
        using var pairResponse = await plain.PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "No XSRF", "linux", "1.0.0"),
            Token);
        pairResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var paired = (await pairResponse.Content.ReadFromJsonAsync<PairedSession>(Token))!;

        using var refreshResponse = await plain.PostAsJsonAsync(
            "/api/connector/refresh",
            new { refreshToken = paired.RefreshToken },
            Token);
        refreshResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var renewed = (await refreshResponse.Content.ReadFromJsonAsync<BearerTokens>(Token))!;

        var authed = NewConnectorClient(renewed.AccessToken);
        using var stateResponse = await authed.PutAsJsonAsync(
            "/api/connector/state",
            new ConnectorStateRequest([], [], "1.0.0", false, false),
            Token);
        stateResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);

        using var deleteResponse = await authed.DeleteAsync("/api/connector", Token);
        deleteResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
    }

    [Fact]
    public async Task A_removed_connector_gets_401_on_its_next_request_and_refresh()
    {
        var owner = await SeedPerson("removed-connector");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId);

        using (var before = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false)))
        {
            before.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        (await client.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NoContent);

        using var nextRequest = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false));
        using var nextRefresh = await SendRefresh(paired.RefreshToken);

        nextRequest.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nextRefresh.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task A_removed_member_gets_401()
    {
        var owner = await SeedPerson("cascade-owner");
        var member = await SeedMember(owner.SpaceId, "cascade-member", MembershipRole.Member);
        var memberClient = await SignIn(member.Email, member.Password);
        var paired = await PairConnector(memberClient, owner.SpaceId, name: "Member's Mac");

        using (var before = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false)))
        {
            before.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        await using (var scope = Services.CreateAsyncScope())
        {
            var removed = await scope.ServiceProvider.GetRequiredService<AccountService>()
                .RemoveMember(owner.SpaceId, owner.UserId, member.UserId, Token);
            removed.Should().BeTrue();
        }

        using var nextRequest = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false));
        using var nextRefresh = await SendRefresh(paired.RefreshToken);

        nextRequest.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nextRefresh.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task A_changed_stamp_gets_401()
    {
        var owner = await SeedPerson("stamp-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId);

        using (var before = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false)))
        {
            before.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        await using (var connection = new NpgsqlConnection(AdminConnectionString))
        {
            await connection.OpenAsync(Token);
            await using var command = new NpgsqlCommand(
                "UPDATE connectors SET credential_stamp = @stamp WHERE id = @id",
                connection);
            command.Parameters.AddWithValue("stamp", Guid.CreateVersion7());
            command.Parameters.AddWithValue("id", paired.ConnectorId);
            (await command.ExecuteNonQueryAsync(Token)).Should().Be(1);
        }

        using var nextRequest = await SendState(paired.AccessToken, new ConnectorStateRequest([], [], "1.0.0", false, false));
        using var nextRefresh = await SendRefresh(paired.RefreshToken);

        nextRequest.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nextRefresh.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task A_refresh_token_unused_for_30_days_gets_401()
    {
        var owner = await SeedPerson("thirty-days");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId);

        // Refreshing at day 20 renews the 30-day refresh lifetime.
        Time.Advance(TimeSpan.FromDays(20));
        var renewed = await ReadTokens(await SendRefresh(paired.RefreshToken));

        Time.Advance(TimeSpan.FromDays(20));
        var renewedAgain = await ReadTokens(await SendRefresh(renewed.RefreshToken));

        // Left unused for 30 days, refresh fails with 401.
        Time.Advance(TimeSpan.FromDays(30).Add(TimeSpan.FromMinutes(1)));
        using var expired = await SendRefresh(renewedAgain.RefreshToken);

        expired.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    #endregion

    #region Private Methods

    private static string MaterializeRoute(string raw, Guid spaceId)
    {
        var result = Regex.Replace(raw, @"\{spaceId(?::[^}]*)?\}", spaceId.ToString(), RegexOptions.IgnoreCase);
        result = Regex.Replace(result, @"\{[^}:]+:guid\}", _ => Guid.CreateVersion7().ToString(), RegexOptions.IgnoreCase);
        result = Regex.Replace(result, @"\{[^}]+\}", "test");
        return result.TrimEnd('/');
    }

    private Task<HttpResponseMessage> SendWithCookie(ApiClient cookieClient, HttpMethod method, string path)
    {
        if (method == HttpMethod.Put)
        {
            return cookieClient.Put(path, new ConnectorStateRequest([], [], "1.0.0", false, false));
        }

        if (method == HttpMethod.Delete)
        {
            return cookieClient.Delete(path);
        }

        if (method == HttpMethod.Post)
        {
            return cookieClient.Post(path, new { });
        }

        return cookieClient.Get(path);
    }

    #endregion
}
