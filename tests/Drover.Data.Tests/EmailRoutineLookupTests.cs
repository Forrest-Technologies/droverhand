namespace Drover.Data.Tests;

/// <summary>
/// <c>sys.find_email_routine(hash)</c> finds the email routine a message's address names, in whatever space it is. It
/// takes the hex SHA-256 of the address's local part, so the plain address never reaches SQL, and returns the space, the
/// schedule, and the owner and nothing else. Only an enabled email routine matches, and a call routine's key can never
/// find one, nor one of its hashes find a call routine.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class EmailRoutineLookupTests(PostgresFixture postgres)
{
    #region What Is Found

    [Fact]
    public async Task An_enabled_email_routine_is_found_by_the_hash_of_its_address_from_any_space_and_nothing_else_is()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var inB = await SaveRoutine(provider, world.SpaceB, world.UserB1, ScheduleTrigger.Email, enabled: true);
        var off = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Email, enabled: false);
        var called = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Call, enabled: true);
        var timed = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Time, enabled: true);

        var found = await Find(inB.Hash);

        found.Should().ContainSingle().Which.Should().Be(new EmailRoutine(world.SpaceB, inB.Id, world.UserB1));
        (await Find(off.Hash)).Should().BeEmpty("a routine that is off is not found, as an unknown one is not");
        (await Find(called.Hash)).Should().BeEmpty("a call routine has no email address hash");
        (await Find(timed.Hash)).Should().BeEmpty("a time routine has no email address");
        (await Find(Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)))).Should().BeEmpty();
        (await Find(string.Empty)).Should().BeEmpty();
        (await Find("not a hash")).Should().BeEmpty("a malformed hash is a miss, not an error another answer could be told apart by");
    }

    [Fact]
    public async Task The_repository_finds_the_routine_in_a_transaction_with_no_tenant()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var routine = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Email, enabled: true);

        await using var session = await TenantSession.Open(provider, null, null);
        var found = await new BotScheduleRepository(session.Db).FindEmailRoutine(routine.Hash, TestContext.Current.CancellationToken);

        found.Should().Be(new EmailRoutine(world.SpaceA, routine.Id, world.UserA1));
    }

    [Fact]
    public async Task Another_spaces_routine_is_found_through_the_function_and_never_becomes_visible_in_a_tenant()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var theirs = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Email, enabled: true);

        var asB = await QueryAs(
            postgres.AppConnectionString(),
            world.SpaceB,
            world.UserB1,
            "SELECT id FROM bot_schedules WHERE id = @id",
            ("id", theirs.Id));
        var found = await Query(
            postgres.AppConnectionString(),
            "SELECT space_id, schedule_id, owner_user_id FROM sys.find_email_routine(@hash)",
            ("hash", theirs.Hash));

        asB.Should().BeEmpty("row-level security shows space B nothing of space A");
        found.Should().ContainSingle().Which.Should().Equal(world.SpaceA, theirs.Id, world.UserA1);
    }

    #endregion

    #region What It Returns

    [Fact]
    public async Task The_lookup_returns_the_space_the_schedule_and_the_owner_and_never_the_address_the_senders_or_the_prompt()
    {
        var columns = await Query(
            postgres.AdminConnectionString,
            """
            SELECT array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_proc p, unnest(p.proargnames, p.proargmodes) WITH ORDINALITY a(attname, mode, attnum)
            WHERE p.pronamespace = 'sys'::regnamespace AND p.proname = 'find_email_routine' AND a.mode = 't'
            """);
        var readable = await Query(
            postgres.AdminConnectionString,
            """
            SELECT has_column_privilege('drover_system', 'public.bot_schedules', 'email_key_hash', 'SELECT'),
                   has_column_privilege('drover_system', 'public.bot_schedules', 'email_senders', 'SELECT'),
                   has_column_privilege('drover_system', 'public.bot_schedules', 'email_sender_rule', 'SELECT'),
                   has_column_privilege('drover_system', 'public.bot_schedules', 'prompt', 'SELECT'),
                   has_column_privilege('drover_system', 'public.bot_schedules', 'call_secret_hash', 'SELECT')
            """);

        ((string[])columns.Single()[0]!).Should().Equal("space_id", "schedule_id", "owner_user_id");
        readable.Single().Should().Equal(true, false, false, false, false);
    }

    [Fact]
    public async Task A_call_key_never_finds_an_email_routine_and_an_address_hash_never_finds_a_call_routine()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var emailed = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Email, enabled: true);
        var callKey = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(24));
        var called = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Call, enabled: true, callKey: callKey);

        (await Find(callKey)).Should().BeEmpty("a call key is not an email address hash");
        (await FindCall(emailed.Hash)).Should().BeEmpty("an address hash never matches a call routine");
        (await FindCall(callKey)).Should().ContainSingle().Which.ScheduleId.Should().Be(called.Id);
        (await Find(emailed.Hash)).Should().ContainSingle().Which.ScheduleId.Should().Be(emailed.Id);
    }

    [Fact]
    public async Task Only_a_lookup_that_found_a_routine_writes_an_audit_row()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var routine = await SaveRoutine(provider, world.SpaceA, world.UserA1, ScheduleTrigger.Email, enabled: true);
        var before = await CountAudit();

        await Find(Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)));
        await Find(string.Empty);
        var afterUnknown = await CountAudit();
        await Find(routine.Hash);

        afterUnknown.Should().Be(before, "anyone may write to a mailbox, so an unknown address must not grow sys.audit");
        (await CountAudit()).Should().Be(before + 1, "a lookup that found a routine is audited once");
    }

    #endregion

    #region Private Methods

    private async Task<long> CountAudit() =>
        (long)(await Query(postgres.AdminConnectionString, "SELECT count(*) FROM sys.audit WHERE function_name = 'find_email_routine'")).Single()[0]!;

    private static async Task<(Guid Id, string Hash)> SaveRoutine(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        ScheduleTrigger trigger,
        bool enabled,
        string? callKey = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var localPart = $"routine-{Guid.NewGuid():N}";
        var hash = Hash(localPart);
        var call = trigger is ScheduleTrigger.Call;
        var email = trigger is ScheduleTrigger.Email;
        var schedule = new BotSchedule
        {
            BotId = bot.Id,
            OwnerUserId = userId,
            Trigger = trigger,
            Cron = trigger is ScheduleTrigger.Time ? "0 9 * * *" : string.Empty,
            TimeZone = trigger is ScheduleTrigger.Time ? "UTC" : string.Empty,
            Prompt = "Look at what came in.",
            Enabled = enabled,
            CallKey = call ? callKey ?? Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)) : null,
            CallSecretHash = call ? SHA256.HashData(RandomNumberGenerator.GetBytes(32)) : null,
            EmailKeyHash = email ? SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(localPart)) : null,
            EmailSenderRule = EmailSenderRule.ListedSenders,
            EmailSenders = ["example.test"],
        };
        session.Db.BotSchedules.Add(schedule);
        await session.Commit();
        return (schedule.Id, hash);
    }

    private async Task<List<EmailRoutine>> Find(string hash) =>
        [.. (await Query(
                postgres.AppConnectionString(),
                "SELECT space_id, schedule_id, owner_user_id FROM sys.find_email_routine(@hash)",
                ("hash", hash)))
            .Select(row => new EmailRoutine((Guid)row[0]!, (Guid)row[1]!, (Guid)row[2]!))];

    private async Task<List<CalledRoutine>> FindCall(string hash) =>
        [.. (await Query(
                postgres.AppConnectionString(),
                "SELECT space_id, schedule_id, owner_user_id FROM sys.find_call_routine(@key)",
                ("key", hash)))
            .Select(row => new CalledRoutine((Guid)row[0]!, (Guid)row[1]!, (Guid)row[2]!))];

    private static string Hash(string localPart) => Convert.ToHexStringLower(SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(localPart)));

    private static async Task<List<object?[]>> QueryAs(string connectionString, Guid space, Guid user, string sql, params (string Name, object? Value)[] parameters)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        await using var transaction = await connection.BeginTransactionAsync();
        await using (var set = new NpgsqlCommand("SELECT set_config('drover.space_id', @space, true), set_config('drover.user_id', @user, true)", connection, transaction))
        {
            set.Parameters.AddWithValue("space", space.ToString());
            set.Parameters.AddWithValue("user", user.ToString());
            await set.ExecuteScalarAsync();
        }

        await using var command = new NpgsqlCommand(sql, connection, transaction);

        foreach (var (name, value) in parameters)
        {
            command.Parameters.AddWithValue(name, value ?? DBNull.Value);
        }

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

    private static async Task<List<object?[]>> Query(string connectionString, string sql, params (string Name, object? Value)[] parameters)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(sql, connection);

        foreach (var (name, value) in parameters)
        {
            command.Parameters.AddWithValue(name, value ?? DBNull.Value);
        }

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
