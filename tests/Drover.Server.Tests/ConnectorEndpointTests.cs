namespace Drover.Server.Tests;

public sealed class ConnectorEndpointTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_member_lists_only_their_own_paired_connectors()
    {
        var owner = await SeedPerson("list-owner");
        var member = await SeedMember(owner.SpaceId, "list-member", MembershipRole.Member);
        var outsider = await SeedPerson("list-outsider");

        var ownerClient = await SignIn(owner.Email, owner.Password);
        var memberClient = await SignIn(member.Email, member.Password);
        var outsiderClient = await SignIn(outsider.Email, outsider.Password);

        var ownerPaired = await PairConnector(ownerClient, owner.SpaceId, name: "Owner Mac");
        await CreatePairingCode(ownerClient, owner.SpaceId);

        var memberPaired = await PairConnector(memberClient, owner.SpaceId, name: "Member Linux");
        await CreatePairingCode(memberClient, owner.SpaceId);

        await PairConnector(outsiderClient, outsider.SpaceId, name: "Outsider PC");

        var ownerList = await ListConnectors(ownerClient, owner.SpaceId);
        var memberList = await ListConnectors(memberClient, owner.SpaceId);

        ownerList.Should().ContainSingle().Which.Id.Should().Be(ownerPaired.ConnectorId);
        memberList.Should().ContainSingle().Which.Id.Should().Be(memberPaired.ConnectorId);
    }

    [Fact]
    public async Task Another_member_and_another_space_get_404_on_delete_and_the_row_stays()
    {
        var owner = await SeedPerson("del-owner");
        var memberOne = await SeedMember(owner.SpaceId, "del-member-1", MembershipRole.Member);
        var memberTwo = await SeedMember(owner.SpaceId, "del-member-2", MembershipRole.Member);
        var outsider = await SeedPerson("del-outsider");

        var memberOneClient = await SignIn(memberOne.Email, memberOne.Password);
        var memberTwoClient = await SignIn(memberTwo.Email, memberTwo.Password);
        var outsiderClient = await SignIn(outsider.Email, outsider.Password);

        var paired = await PairConnector(memberOneClient, owner.SpaceId, name: "Private Mac");

        (await memberTwoClient.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await outsiderClient.Delete($"/api/spaces/{outsider.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await outsiderClient.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);

        var remaining = await ListConnectors(memberOneClient, owner.SpaceId);
        remaining.Should().ContainSingle().Which.Id.Should().Be(paired.ConnectorId);
    }

    [Fact]
    public async Task An_admin_cannot_list_or_delete_a_members_connector()
    {
        var owner = await SeedPerson("admin-owner");
        var admin = await SeedMember(owner.SpaceId, "admin-user", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "plain-member", MembershipRole.Member);

        var ownerClient = await SignIn(owner.Email, owner.Password);
        var adminClient = await SignIn(admin.Email, admin.Password);
        var memberClient = await SignIn(member.Email, member.Password);

        var paired = await PairConnector(memberClient, owner.SpaceId, name: "Member Laptop");

        (await ListConnectors(adminClient, owner.SpaceId)).Should().BeEmpty();
        (await ListConnectors(ownerClient, owner.SpaceId)).Should().BeEmpty();

        (await adminClient.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await ownerClient.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);

        (await ListConnectors(memberClient, owner.SpaceId))
            .Should().ContainSingle().Which.Id.Should().Be(paired.ConnectorId);
    }

    [Fact]
    public async Task A_connector_removes_itself_with_delete_api_connector_and_its_next_request_gets_401()
    {
        var owner = await SeedPerson("self-delete-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Declined laptop");

        var connectorClient = NewConnectorClient(paired.AccessToken);
        using var removed = await connectorClient.DeleteAsync("/api/connector", Token);
        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);

        using var nextState = await SendState(
            paired.AccessToken,
            new ConnectorStateRequest([], [], "1.0.0", false, false));
        using var nextDelete = await connectorClient.DeleteAsync("/api/connector", Token);
        using var nextRefresh = await SendRefresh(paired.RefreshToken);

        nextState.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nextDelete.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        nextRefresh.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await ListConnectors(client, owner.SpaceId)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_person_chooses_the_bots_that_may_use_their_computer_and_the_list_shows_them()
    {
        var owner = await SeedPerson("bots-owner");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Desk Mac");
        var writer = await SeedBot(owner.SpaceId, owner.UserId, "Writer");
        var helper = await SeedBot(owner.SpaceId, owner.UserId, "Helper");

        var before = (await ListConnectors(client, owner.SpaceId)).Single();
        using var response = await client.Put(
            $"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots",
            new ConnectorBotsRequest(true, [writer, helper, writer]));
        var after = (await ListConnectors(client, owner.SpaceId)).Single();

        before.OnlyChosenBots.Should().BeFalse();
        before.ChosenBots.Should().BeEmpty();
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        (await response.Content.ReadFromJsonAsync<ConnectorSummary>(Token))!.ChosenBots.Should().BeEquivalentTo(after.ChosenBots);
        after.OnlyChosenBots.Should().BeTrue();
        after.ChosenBots!.Select(bot => bot.Name).Should().Equal("Helper", "Writer");
    }

    [Fact]
    public async Task Turning_the_switch_off_keeps_the_chosen_bots_for_next_time()
    {
        var owner = await SeedPerson("bots-keep");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Desk Mac");
        var writer = await SeedBot(owner.SpaceId, owner.UserId, "Writer");

        (await client.Put($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots", new ConnectorBotsRequest(true, [writer])))
            .StatusCode.Should().Be(HttpStatusCode.OK);
        (await client.Put($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots", new ConnectorBotsRequest(false, [writer])))
            .StatusCode.Should().Be(HttpStatusCode.OK);

        var listed = (await ListConnectors(client, owner.SpaceId)).Single();
        listed.OnlyChosenBots.Should().BeFalse();
        listed.ChosenBots!.Should().ContainSingle().Which.Id.Should().Be(writer);
    }

    [Fact]
    public async Task A_bot_of_another_space_is_refused_and_nothing_changes()
    {
        var owner = await SeedPerson("bots-refuse");
        var outsider = await SeedPerson("bots-refuse-outsider");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Desk Mac");
        var theirs = await SeedBot(outsider.SpaceId, outsider.UserId, "Theirs");

        using var response = await client.Put(
            $"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots",
            new ConnectorBotsRequest(true, [theirs]));

        response.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        var listed = (await ListConnectors(client, owner.SpaceId)).Single();
        listed.OnlyChosenBots.Should().BeFalse();
        listed.ChosenBots.Should().BeEmpty();
    }

    [Fact]
    public async Task Another_member_or_an_admin_cannot_choose_the_bots_of_a_members_computer()
    {
        var owner = await SeedPerson("bots-admin");
        var admin = await SeedMember(owner.SpaceId, "bots-admin-user", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "bots-plain-member", MembershipRole.Member);
        var adminClient = await SignIn(admin.Email, admin.Password);
        var memberClient = await SignIn(member.Email, member.Password);
        var paired = await PairConnector(memberClient, owner.SpaceId, name: "Member Laptop");
        var bot = await SeedBot(owner.SpaceId, owner.UserId, "Writer");

        (await adminClient.Put($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots", new ConnectorBotsRequest(true, [bot])))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);

        (await ListConnectors(memberClient, owner.SpaceId)).Single().OnlyChosenBots.Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private async Task<List<ConnectorSummary>> ListConnectors(ApiClient client, Guid spaceId)
    {
        using var response = await client.Get($"/api/spaces/{spaceId}/connectors");
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return (await response.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!;
    }

    #endregion
}
