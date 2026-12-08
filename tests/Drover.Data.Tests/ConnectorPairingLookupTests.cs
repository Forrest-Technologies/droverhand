namespace Drover.Data.Tests;

/// <summary>
/// <c>sys.connector_for_pairing_code(text)</c> resolves a live, unused pairing code hash across spaces to
/// <c>(space_id, user_id, connector_id)</c> only, and audits only lookups that matched.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ConnectorPairingLookupTests(PostgresFixture postgres)
{
    #region Lookup Behavior

    [Fact]
    public async Task Finds_a_live_code_by_hash_and_returns_ids_only()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var hash = NewHash();
        var connectorId = await SaveConnector(
            provider,
            world.SpaceB,
            world.UserB1,
            pairingCodeHash: hash,
            pairingExpiresAt: DateTimeOffset.UtcNow.AddMinutes(10),
            pairedAt: null);

        // Lookup with no tenant set finds the live row in Space B.
        var found = await Find(hash);
        found.Should().ContainSingle().Which.Should().Be(new ConnectorPairingTarget(world.SpaceB, world.UserB1, connectorId));

        // Repository lookup works in a no-tenant transaction.
        await using (var noTenant = await TenantSession.Open(provider, null, null))
        {
            var viaRepo = await new ConnectorRepository(noTenant.Db)
                .FindForPairingCode(hash, TestContext.Current.CancellationToken);
            viaRepo.Should().Be(new ConnectorPairingTarget(world.SpaceB, world.UserB1, connectorId));
        }

        // Result columns declared by the function are exactly space_id, user_id, connector_id.
        var columns = await Query(
            postgres.AdminConnectionString,
            """
            SELECT array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_proc p, unnest(p.proargnames, p.proargmodes) WITH ORDINALITY a(attname, mode, attnum)
            WHERE p.pronamespace = 'sys'::regnamespace
              AND p.proname = 'connector_for_pairing_code'
              AND a.mode = 't'
            """);
        ((string[])columns.Single()[0]!).Should().Equal("space_id", "user_id", "connector_id");

        // drover_system has no SELECT privilege on sensitive or unrelated columns.
        var unreadable = await Query(
            postgres.AdminConnectionString,
            """
            SELECT has_column_privilege('drover_system', 'public.connectors', 'name', 'SELECT'),
                   has_column_privilege('drover_system', 'public.connectors', 'folders', 'SELECT'),
                   has_column_privilege('drover_system', 'public.connectors', 'agents', 'SELECT'),
                   has_column_privilege('drover_system', 'public.connectors', 'credential_stamp', 'SELECT')
            """);
        unreadable.Single().Should().Equal(false, false, false, false);
    }

    [Fact]
    public async Task An_expired_or_used_code_is_not_found()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;

        var expiredHash = NewHash();
        await SaveConnector(
            provider,
            world.SpaceA,
            world.UserA1,
            pairingCodeHash: expiredHash,
            pairingExpiresAt: now.AddMinutes(-1),
            pairedAt: null);

        var pairedWithHashStillSet = NewHash();
        await SaveConnector(
            provider,
            world.SpaceA,
            world.UserA1,
            pairingCodeHash: pairedWithHashStillSet,
            pairingExpiresAt: now.AddMinutes(10),
            pairedAt: now.AddMinutes(-1),
            name: "Already paired");

        var consumedHash = NewHash();
        var consumedId = await SaveConnector(
            provider,
            world.SpaceA,
            world.UserA1,
            pairingCodeHash: consumedHash,
            pairingExpiresAt: now.AddMinutes(10),
            pairedAt: null);
        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var consumed = await new ConnectorRepository(asA1.Db).TryConsumePairing(
                consumedId,
                consumedHash,
                "Sam's laptop",
                "macos",
                "1.0.0",
                Guid.CreateVersion7(),
                now,
                TestContext.Current.CancellationToken);
            consumed.Should().BeTrue();
            await asA1.Commit();
        }

        (await Find(expiredHash)).Should().BeEmpty("an expired code must not resolve");
        (await Find(pairedWithHashStillSet)).Should().BeEmpty("a paired row must not resolve even if a hash were present");
        (await Find(consumedHash)).Should().BeEmpty("a consumed code must not resolve a second time");
    }

    #endregion

    #region Audit

    [Fact]
    public async Task An_unknown_hash_writes_no_audit_row()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var expiredHash = NewHash();
        await SaveConnector(
            provider,
            world.SpaceA,
            world.UserA1,
            pairingCodeHash: expiredHash,
            pairingExpiresAt: DateTimeOffset.UtcNow.AddMinutes(-5),
            pairedAt: null);

        var before = await CountAudit();

        (await Find(NewHash())).Should().BeEmpty();
        (await Find(string.Empty)).Should().BeEmpty();
        (await Find(expiredHash)).Should().BeEmpty();

        (await CountAudit()).Should().Be(before, "unknown or non-live hashes must never grow sys.audit");
    }

    [Fact]
    public async Task A_found_code_writes_one_audit_row()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var hash = NewHash();
        await SaveConnector(
            provider,
            world.SpaceA,
            world.UserA1,
            pairingCodeHash: hash,
            pairingExpiresAt: DateTimeOffset.UtcNow.AddMinutes(10),
            pairedAt: null);

        var before = await CountAudit();

        var found = await Find(hash);

        found.Should().ContainSingle();
        (await CountAudit()).Should().Be(before + 1);
        var latest = await Query(
            postgres.AdminConnectionString,
            """
            SELECT caller, row_count
            FROM sys.audit
            WHERE function_name = 'connector_for_pairing_code'
            ORDER BY id DESC
            LIMIT 1
            """);
        latest.Single().Should().Equal("drover_app", 1);
    }

    #endregion

    #region Private Methods

    private static string NewHash() => Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32));

    private async Task<long> CountAudit() =>
        (long)(await Query(
            postgres.AdminConnectionString,
            "SELECT count(*) FROM sys.audit WHERE function_name = 'connector_for_pairing_code'")).Single()[0]!;

    private static async Task<Guid> SaveConnector(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        string? pairingCodeHash,
        DateTimeOffset? pairingExpiresAt,
        DateTimeOffset? pairedAt,
        string? name = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connector = new Connector
        {
            AudienceUserId = userId,
            Name = name ?? (pairedAt is null ? string.Empty : $"Laptop {Guid.CreateVersion7():N}"),
            Platform = pairedAt is null ? string.Empty : "linux",
            PairingCodeHash = pairingCodeHash,
            PairingExpiresAt = pairingExpiresAt,
            PairedAt = pairedAt,
        };
        new ConnectorRepository(session.Db).Add(connector);
        await session.Commit();
        return connector.Id;
    }

    private async Task<List<ConnectorPairingTarget>> Find(string hash)
    {
        await using var connection = new NpgsqlConnection(postgres.AppConnectionString());
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT space_id, user_id, connector_id FROM sys.connector_for_pairing_code(@hash)",
            connection);
        command.Parameters.AddWithValue("hash", hash);
        await using var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken);
        List<ConnectorPairingTarget> found = [];

        while (await reader.ReadAsync(TestContext.Current.CancellationToken))
        {
            found.Add(new ConnectorPairingTarget(reader.GetGuid(0), reader.GetGuid(1), reader.GetGuid(2)));
        }

        return found;
    }

    private static async Task<List<object?[]>> Query(string connectionString, string sql)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(sql, connection);
        await using var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken);
        List<object?[]> rows = [];

        while (await reader.ReadAsync(TestContext.Current.CancellationToken))
        {
            var row = new object[reader.FieldCount];
            reader.GetValues(row);
            rows.Add(row);
        }

        return rows;
    }

    #endregion
}
