namespace Drover.Server.Tests;

public sealed class ConnectorPairingTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_code_is_twelve_characters_and_stored_only_as_a_hash()
    {
        var owner = await SeedPerson("pairing-owner");
        var client = await SignIn(owner.Email, owner.Password);

        var pairing = await CreatePairingCode(client, owner.SpaceId);

        Regex.IsMatch(pairing.Code, "^[A-HJ-NP-Z2-9]{4}(-[A-HJ-NP-Z2-9]{4}){2}$")
            .Should().BeTrue($"code '{pairing.Code}' must match the 12-character format");

        var normalized = pairing.Code.Replace("-", string.Empty, StringComparison.Ordinal);
        var expectedHash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(normalized)));

        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT * FROM connectors WHERE id = @id",
            connection);
        command.Parameters.AddWithValue("id", pairing.ConnectorId);
        await using var reader = await command.ExecuteReaderAsync(Token);

        (await reader.ReadAsync(Token)).Should().BeTrue();

        for (var ordinal = 0; ordinal < reader.FieldCount; ordinal++)
        {
            var value = await reader.IsDBNullAsync(ordinal, Token) ? null : reader.GetValue(ordinal)?.ToString();
            value.Should().NotBe(pairing.Code, $"column '{reader.GetName(ordinal)}' must never hold the plaintext code");
            value.Should().NotBe(normalized, $"column '{reader.GetName(ordinal)}' must never hold the normalized code");
        }

        reader["pairing_code_hash"].Should().Be(expectedHash);
        (await reader.IsDBNullAsync(reader.GetOrdinal("paired_at"), Token)).Should().BeTrue();
    }

    [Fact]
    public async Task A_code_works_once()
    {
        var owner = await SeedPerson("once-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(client, owner.SpaceId);

        using var first = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Work laptop", "macos", "1.0.0"),
            Token);
        using var second = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Work laptop", "macos", "1.0.0"),
            Token);

        first.StatusCode.Should().Be(HttpStatusCode.OK);
        second.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task Two_exchanges_at_once_pair_one_connector()
    {
        var owner = await SeedPerson("race-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(client, owner.SpaceId);

        var responses = await Task.WhenAll(Enumerable.Range(0, 20).Select(index =>
            NewOutsideClient().PostAsJsonAsync(
                "/api/connector/pair",
                new PairConnectorRequest(pairing.Code, $"Laptop {index}", "linux", "1.0.0"),
                Token)));

        try
        {
            responses.Count(response => response.StatusCode == HttpStatusCode.OK).Should().Be(1);
            responses.Count(response => response.StatusCode == HttpStatusCode.Unauthorized).Should().Be(19);
        }
        finally
        {
            foreach (var response in responses)
            {
                response.Dispose();
            }
        }

        using var listResponse = await client.Get($"/api/spaces/{owner.SpaceId}/connectors");
        listResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var listed = (await listResponse.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!;
        listed.Should().ContainSingle();
    }

    [Fact]
    public async Task A_code_fails_after_ten_minutes()
    {
        var owner = await SeedPerson("expiry-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var pairing = await CreatePairingCode(client, owner.SpaceId);

        Time.Advance(TimeSpan.FromMinutes(10));

        using var response = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Late laptop", "windows", "1.0.0"),
            Token);

        response.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public async Task A_wrong_code_gets_401_and_the_eleventh_gets_429()
    {
        await using var rateLimited = NewPeerServer(new Dictionary<string, string?>());
        var client = NewClient(rateLimited, remoteIp: "198.51.100.42");
        List<HttpStatusCode> statuses = [];

        for (var attempt = 0; attempt < 11; attempt++)
        {
            using var response = await client.PostWithoutToken(
                "/api/connector/pair",
                new PairConnectorRequest("AAAA-BBBB-CCCC", "Unknown", "linux", "1.0.0"));
            statuses.Add(response.StatusCode);
        }

        statuses.Take(10).Should().AllBeEquivalentTo(HttpStatusCode.Unauthorized);
        statuses[10].Should().Be(HttpStatusCode.TooManyRequests);
    }

    [Fact]
    public async Task A_new_code_removes_the_callers_unpaired_rows()
    {
        var owner = await SeedPerson("replace-owner");
        var other = await SeedMember(owner.SpaceId, "replace-member", MembershipRole.Member);
        var ownerClient = await SignIn(owner.Email, owner.Password);
        var otherClient = await SignIn(other.Email, other.Password);

        var first = await CreatePairingCode(ownerClient, owner.SpaceId);
        var otherPending = await CreatePairingCode(otherClient, owner.SpaceId);
        var second = await CreatePairingCode(ownerClient, owner.SpaceId);

        second.ConnectorId.Should().NotBe(first.ConnectorId);

        using var firstAttempt = await NewOutsideClient().PostAsJsonAsync(
            "/api/connector/pair",
            new PairConnectorRequest(first.Code, "Old", "macos", "1.0.0"),
            Token);
        firstAttempt.StatusCode.Should().Be(HttpStatusCode.Unauthorized);

        var pairedOwner = await PairWithCode(second.Code, "Owner laptop", "macos", "1.0.0");
        pairedOwner.ConnectorId.Should().Be(second.ConnectorId);

        // Creating a new code must never touch another member's pending pairing code.
        var pairedOther = await PairWithCode(otherPending.Code, "Other laptop", "linux", "1.0.0");
        pairedOther.ConnectorId.Should().Be(otherPending.ConnectorId);
    }

    [Fact]
    public async Task The_eleventh_connector_is_refused()
    {
        var owner = await SeedPerson("cap-owner");
        var client = await SignIn(owner.Email, owner.Password);

        for (var index = 1; index <= ConnectorService.MaxPairedPerSpace; index++)
        {
            await PairConnector(client, owner.SpaceId, name: $"Computer {index}");
        }

        using var eleventh = await client.Post($"/api/spaces/{owner.SpaceId}/connectors/pairing");
        eleventh.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        var body = await eleventh.Content.ReadAsStringAsync(Token);
        body.Should().Contain("10");
    }

    [Fact]
    public async Task The_pair_answer_names_the_account_and_space_and_no_contract_type_holds_a_token()
    {
        var owner = await SeedPerson("Sam");
        var client = await SignIn(owner.Email, owner.Password);

        var paired = await PairConnector(client, owner.SpaceId, name: "Sam's laptop");

        paired.AccountName.Should().Be("Sam");
        paired.SpaceName.Should().Be("Sam");
        paired.ConnectorName.Should().Be("Sam's laptop");
        paired.AccessToken.Should().NotBeNullOrWhiteSpace();
        paired.RefreshToken.Should().NotBeNullOrWhiteSpace();

        var connectorTypes = typeof(ConnectorSummary).Assembly.GetExportedTypes()
            .Where(type => type.Namespace == "Drover.Contracts.Connectors"
                || type.Namespace?.StartsWith("Drover.Contracts.Connectors.", StringComparison.Ordinal) == true)
            .ToList();

        connectorTypes.Should().NotBeEmpty();

        string[] forbiddenWords =
            ["token", "secret", "credential", "password", "apikey", "passphrase", "privatekey", "ciphertext"];

        var offenders = connectorTypes
            .SelectMany(type => type.GetProperties(BindingFlags.Public | BindingFlags.Instance))
            .Where(property => forbiddenWords.Any(word =>
                property.Name.Contains(word, StringComparison.OrdinalIgnoreCase)))
            .Select(property => $"{property.DeclaringType!.Name}.{property.Name}")
            .ToList();

        offenders.Should().BeEmpty("no contract type in Drover.Contracts.Connectors may hold a token or credential");
    }

    [Fact]
    public async Task A_second_computer_with_the_same_name_gets_a_number()
    {
        var owner = await SeedPerson("number-owner");
        var client = await SignIn(owner.Email, owner.Password);

        var first = await PairConnector(client, owner.SpaceId, name: "Sam's laptop");
        var second = await PairConnector(client, owner.SpaceId, name: "sam's laptop");
        var third = await PairConnector(client, owner.SpaceId, name: "Sam's laptop");

        first.ConnectorName.Should().Be("Sam's laptop");
        second.ConnectorName.Should().Be("sam's laptop 2");
        third.ConnectorName.Should().Be("Sam's laptop 3");

        (await client.Delete($"/api/spaces/{owner.SpaceId}/connectors/{second.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NoContent);

        var fourth = await PairConnector(client, owner.SpaceId, name: "Sam's laptop");
        fourth.ConnectorName.Should().Be("Sam's laptop 2");
    }

    [Fact]
    public async Task Pairing_is_refused_when_allow_local_connectors_is_off()
    {
        var owner = await SeedPerson("policy-owner");
        var openClient = await SignIn(owner.Email, owner.Password);
        var pendingBeforeSwitch = await CreatePairingCode(openClient, owner.SpaceId);

        var disabledSettings = new Dictionary<string, string?>(Settings)
        {
            ["Drover:Policy:Rules:AllowLocalConnectors"] = "false",
        };
        await using var disabled = NewPeerServer(disabledSettings);
        var client = NewClient(disabled);
        (await client.SignIn(owner.Email, owner.Password)).StatusCode.Should().Be(HttpStatusCode.OK);

        using var createResponse = await client.Post($"/api/spaces/{owner.SpaceId}/connectors/pairing");
        createResponse.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await createResponse.Content.ReadAsStringAsync(Token))
            .Should().Contain(nameof(DeploymentPolicy.AllowLocalConnectors));

        using var pairResponse = await NewClient(disabled).PostWithoutToken(
            "/api/connector/pair",
            new PairConnectorRequest(pendingBeforeSwitch.Code, "Blocked laptop", "linux", "1.0.0"));
        pairResponse.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await pairResponse.Content.ReadAsStringAsync(Token))
            .Should().Contain(nameof(DeploymentPolicy.AllowLocalConnectors));
    }

    #endregion
}
