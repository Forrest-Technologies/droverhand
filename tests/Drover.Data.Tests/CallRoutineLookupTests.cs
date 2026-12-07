namespace Drover.Data.Tests;

/// <summary>
/// <c>sys.find_call_routine(key)</c> finds the call routine a call from another system names, in whatever space it is.
/// It returns the space, the schedule, and the owner, and nothing else; only an enabled call routine matches.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class CallRoutineLookupTests(PostgresFixture postgres)
{
    #region What Is Found

    [Fact]
    public async Task An_enabled_call_routine_is_found_by_its_key_from_any_space_and_nothing_else_is()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var inB = await SaveRoutine(provider, world.SpaceB, world.UserB1, ScheduleTrigger.Call, enabled: true);
        var off = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Call, enabled: false);
        var timed = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Time, enabled: true);

        var found = await Find(inB.Key);

        found.Should().ContainSingle().Which.Should().Be(new CalledRoutine(world.SpaceB, inB.Id, world.UserB1));
        (await Find(off.Key)).Should().BeEmpty("a routine that is off is not found, as an unknown one is not");
        (await Find(timed.Key)).Should().BeEmpty("a time routine has no address");
        (await Find(Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)))).Should().BeEmpty();
        (await Find(string.Empty)).Should().BeEmpty();
    }

    [Fact]
    public async Task The_repository_finds_the_routine_in_a_transaction_with_no_tenant()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var routine = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Call, enabled: true);

        await using var session = await TenantSession.Open(provider, null, null);
        var found = await new BotScheduleRepository(session.Db).FindCallRoutine(routine.Key, TestContext.Current.CancellationToken);

        found.Should().Be(new CalledRoutine(world.SpaceA, routine.Id, world.UserA1));
    }

    [Fact]
    public async Task The_lookup_returns_the_space_the_schedule_and_the_owner_and_never_the_secret_or_the_prompt()
    {
        var columns = await Query(
            postgres.AdminConnectionString,
            """
            SELECT array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_proc p, unnest(p.proargnames, p.proargmodes) WITH ORDINALITY a(attname, mode, attnum)
            WHERE p.pronamespace = 'sys'::regnamespace AND p.proname = 'find_call_routine' AND a.mode = 't'
            """);
        var readable = await Query(
            postgres.AdminConnectionString,
            """
            SELECT has_column_privilege('drover_system', 'public.bot_schedules', 'call_secret_hash', 'SELECT'),
                   has_column_privilege('drover_system', 'public.bot_schedules', 'prompt', 'SELECT')
            """);

        ((string[])columns.Single()[0]!).Should().Equal("space_id", "schedule_id", "owner_user_id");
        readable.Single().Should().Equal(false, false);
    }

    [Fact]
    public async Task Only_a_lookup_that_found_a_routine_writes_an_audit_row()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var routine = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Call, enabled: true);
        var before = await CountAudit();

        await Find(Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)));
        await Find(string.Empty);
        var afterUnknown = await CountAudit();
        await Find(routine.Key);

        afterUnknown.Should().Be(before, "anyone may call an address, so an unknown key must not grow sys.audit");
        (await CountAudit()).Should().Be(before + 1, "a lookup that found a routine is audited once");
    }

    #endregion

    #region Private Methods

    private async Task<long> CountAudit() =>
        (long)(await Query(postgres.AdminConnectionString, "SELECT count(*) FROM sys.audit WHERE function_name = 'find_call_routine'")).Single()[0]!;

    private static async Task<(Guid Id, string Key)> SaveRoutine(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        ScheduleTrigger trigger,
        bool enabled)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var key = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        var call = trigger is ScheduleTrigger.Call;
        var schedule = new BotSchedule
        {
            BotId = bot.Id,
            OwnerUserId = userId,
            Trigger = trigger,
            Cron = call ? string.Empty : "0 9 * * *",
            TimeZone = call ? string.Empty : "UTC",
            Prompt = "Look at what came in.",
            Enabled = enabled,
            CallKey = call ? key : null,
            CallSecretHash = call ? SHA256.HashData(RandomNumberGenerator.GetBytes(32)) : null,
        };
        session.Db.BotSchedules.Add(schedule);
        await session.Commit();
        return (schedule.Id, key);
    }

    private async Task<List<CalledRoutine>> Find(string key)
    {
        await using var connection = new NpgsqlConnection(postgres.AppConnectionString());
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("SELECT space_id, schedule_id, owner_user_id FROM sys.find_call_routine(@key)", connection);
        command.Parameters.AddWithValue("key", key);
        await using var reader = await command.ExecuteReaderAsync();
        List<CalledRoutine> found = [];

        while (await reader.ReadAsync())
        {
            found.Add(new CalledRoutine(reader.GetGuid(0), reader.GetGuid(1), reader.GetGuid(2)));
        }

        return found;
    }

    private static async Task<List<object?[]>> Query(string connectionString, string sql)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(sql, connection);
        await using var reader = await command.ExecuteReaderAsync();
        List<object?[]> rows = [];

        while (await reader.ReadAsync())
        {
            var row = new object[reader.FieldCount];
            reader.GetValues(row);
            rows.Add(row);
        }

        return rows;
    }

    #endregion
}
