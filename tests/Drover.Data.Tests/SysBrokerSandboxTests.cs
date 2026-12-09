namespace Drover.Data.Tests;

/// <summary>
/// <c>sys.broker_space_for_sandbox(uuid)</c>: the egress proxy gets a sandbox id and no space. It returns the space id
/// of a running or paused sandbox and nothing else, so a retired, destroyed or unknown sandbox is refused.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class SysBrokerSandboxTests(PostgresFixture postgres)
{
    #region Public Methods

    [Theory]
    [InlineData(SandboxState.Running)]
    [InlineData(SandboxState.Paused)]
    public async Task A_live_sandbox_gives_its_space_id_and_nothing_else(SandboxState state)
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var sandbox = await AddSandbox(provider, world.SpaceB, world.UserB1, state);

        await using var noTenant = await TenantSession.Open(provider, null, null);
        var space = await new SandboxRepository(noTenant.Db).FindSpaceForEgress(sandbox, TestContext.Current.CancellationToken);

        space.Should().Be(world.SpaceB);
    }

    [Theory]
    [InlineData(SandboxState.Creating)]
    [InlineData(SandboxState.Retiring)]
    [InlineData(SandboxState.Destroyed)]
    public async Task A_sandbox_that_is_not_live_gives_nothing(SandboxState state)
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var sandbox = await AddSandbox(provider, world.SpaceA, world.UserA1, state);

        await using var noTenant = await TenantSession.Open(provider, null, null);
        var space = await new SandboxRepository(noTenant.Db).FindSpaceForEgress(sandbox, TestContext.Current.CancellationToken);

        space.Should().BeNull();
    }

    [Fact]
    public async Task An_unknown_id_gives_nothing()
    {
        await using var provider = postgres.BuildServices();

        await using var noTenant = await TenantSession.Open(provider, null, null);
        var space = await new SandboxRepository(noTenant.Db).FindSpaceForEgress(Guid.NewGuid(), TestContext.Current.CancellationToken);

        space.Should().BeNull();
    }

    [Fact]
    public async Task The_function_returns_one_column_named_space_id_and_reads_no_other_sandbox_column()
    {
        var columns = await Query(
            """
            SELECT array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_proc p, unnest(p.proargnames, p.proargmodes) WITH ORDINALITY a(attname, mode, attnum)
            WHERE p.pronamespace = 'sys'::regnamespace AND p.proname = 'broker_space_for_sandbox' AND a.mode = 't'
            """);
        ((string[])columns.Single()[0]!).Should().Equal("space_id");

        var unreadable = await Query(
            """
            SELECT has_column_privilege('drover_system', 'public.sandboxes', 'access_secret_id', 'SELECT'),
                   has_column_privilege('drover_system', 'public.sandboxes', 'provider_sandbox_id', 'SELECT')
            """);
        unreadable.Single().Should().Equal(false, false);
    }

    #endregion

    #region Private Methods

    private async Task<IReadOnlyList<object?[]>> Query(string sql)
    {
        await using var connection = new NpgsqlConnection(postgres.AdminConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(sql, connection);
        await using var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken);
        List<object?[]> rows = [];

        while (await reader.ReadAsync(TestContext.Current.CancellationToken))
        {
            var row = new object?[reader.FieldCount];
            reader.GetValues(row);
            rows.Add(row);
        }

        return rows;
    }

    private static async Task<Guid> AddSandbox(IServiceProvider provider, Guid spaceId, Guid userId, SandboxState state)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var sandbox = new Sandbox
        {
            OwnerBotId = bot.Id,
            Provider = "test",
            ProviderSandboxId = $"sbx{Guid.NewGuid():N}",
            State = state,
        };
        new SandboxRepository(session.Db).Add(sandbox);
        await session.Commit();

        return sandbox.Id;
    }

    #endregion
}
