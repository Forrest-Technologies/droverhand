namespace Drover.Server.Tests;

public sealed class ConnectorAuditTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task Pairing_and_removal_are_audited()
    {
        var owner = await SeedPerson("audit-owner");
        var client = await SignIn(owner.Email, owner.Password);

        var first = await PairConnector(client, owner.SpaceId, name: "Desk Mac", platform: "macos", version: "1.0.0");
        (await client.Delete($"/api/spaces/{owner.SpaceId}/connectors/{first.ConnectorId}"))
            .StatusCode.Should().Be(HttpStatusCode.NoContent);

        var second = await PairConnector(client, owner.SpaceId, name: "Travel Linux", platform: "linux", version: "1.1.0");
        using (var selfDelete = await NewConnectorClient(second.AccessToken).DeleteAsync("/api/connector", Token))
        {
            selfDelete.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var firstEntries = await ReadAudit(owner.SpaceId, owner.UserId, first.ConnectorId);
        firstEntries.Select(entry => entry.Action).Should().Equal("connector.paired", "connector.removed");
        firstEntries.Should().OnlyContain(entry =>
            entry.ActorKind == ActorKind.User
            && entry.ActorId == owner.UserId
            && entry.TargetKind == AuditTargets.Connector
            && entry.TargetId == first.ConnectorId);

        var secondEntries = await ReadAudit(owner.SpaceId, owner.UserId, second.ConnectorId);
        secondEntries.Select(entry => entry.Action).Should().Equal("connector.paired", "connector.removed");
        secondEntries.Should().OnlyContain(entry =>
            entry.ActorKind == ActorKind.User
            && entry.ActorId == owner.UserId
            && entry.TargetKind == AuditTargets.Connector
            && entry.TargetId == second.ConnectorId);
    }

    [Fact]
    public async Task Choosing_the_bots_of_a_computer_is_audited()
    {
        var owner = await SeedPerson("audit-bots");
        var client = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(client, owner.SpaceId, name: "Desk Mac");
        var bot = await SeedBot(owner.SpaceId, owner.UserId, "Writer");

        (await client.Put($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}/bots", new ConnectorBotsRequest(true, [bot])))
            .StatusCode.Should().Be(HttpStatusCode.OK);

        var entry = (await ReadAudit(owner.SpaceId, owner.UserId, paired.ConnectorId)).Last();
        entry.Action.Should().Be("connector.bots_changed");
        entry.ActorId.Should().Be(owner.UserId);
        entry.Data.GetRawText().Should().Contain("only_chosen_bots").And.Contain(bot.ToString());
    }

    #endregion

    #region Private Methods

    private async Task<List<AuditLogEntry>> ReadAudit(Guid spaceId, Guid userId, Guid connectorId)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var entries = await provider.GetRequiredService<DroverDbContext>().AuditLog
            .AsNoTracking()
            .Where(entry => entry.TargetId == connectorId)
            .OrderBy(entry => entry.Id)
            .ToListAsync(Token);
        await work.Commit(Token);
        return entries;
    }

    #endregion
}
