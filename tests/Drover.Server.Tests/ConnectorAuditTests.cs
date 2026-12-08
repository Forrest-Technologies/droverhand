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
