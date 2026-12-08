namespace Drover.Data.Tests;

/// <summary>
/// The email trigger migration on a table that already holds routines: a time routine and a call routine keep their
/// shape and take the sender rule's default, an email routine can be added afterwards, and going back removes it and
/// the columns the old shape cannot hold, leaving a working schema.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class EmailTriggerMigrationTests(PostgresFixture postgres)
{
    #region Private Fields

    private const string Before = "20261208134537_LocalConnectors";

    private const string Migration = "20261208185943_EmailTrigger";

    #endregion

    #region Tests

    [Fact]
    public async Task The_migration_keeps_existing_routines_and_a_working_down_removes_email_routines_and_the_columns()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var botId = await SeedBot(provider, world);
        var (time, call) = await SeedTimeAndCall(provider, world, botId);
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        var kept = await ReadShapes(scratch, time, call);

        kept[time].Should().Be(("time", "0 9 * * *", "listed_senders", (string?)null),
            "a time routine keeps its time and takes the sender rule's default");
        kept[call].Should().Be(("call", string.Empty, "listed_senders", (string?)null));
        var email = await SeedEmail(provider, world, botId);
        await MigrateTo(scratch, Before);

        (await ReadTriggers(scratch)).Should().BeEquivalentTo(["time", "call"],
            "going back removes the email routine the old shape cannot hold");
        (await Scalar(scratch, "SELECT count(*)::int FROM routine_deliveries")).Should().Be(0,
            "its delivery rows go with it");
        (await ReadColumns(scratch)).Should().NotContain(["email_key_hash", "email_sender_rule", "email_senders"]);
        email.Should().NotBe(Guid.Empty);
    }

    #endregion

    #region Private Methods

    private static async Task<Guid> SeedBot(IServiceProvider provider, TenantWorld world)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        await session.Commit();
        return bot.Id;
    }

    private static async Task<(Guid Time, Guid Call)> SeedTimeAndCall(IServiceProvider provider, TenantWorld world, Guid botId)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var time = new BotSchedule
        {
            BotId = botId,
            OwnerUserId = world.UserA1,
            Trigger = ScheduleTrigger.Time,
            Cron = "0 9 * * *",
            TimeZone = "UTC",
            Prompt = "Morning brief.",
            Enabled = false,
        };
        var call = new BotSchedule
        {
            BotId = botId,
            OwnerUserId = world.UserA1,
            Trigger = ScheduleTrigger.Call,
            Cron = string.Empty,
            TimeZone = string.Empty,
            Prompt = "Read what came in.",
            Enabled = false,
            CallKey = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)),
            CallSecretHash = SHA256.HashData(RandomNumberGenerator.GetBytes(32)),
        };
        session.Db.BotSchedules.AddRange(time, call);
        await session.Commit();
        return (time.Id, call.Id);
    }

    private static async Task<Guid> SeedEmail(IServiceProvider provider, TenantWorld world, Guid botId)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var email = new BotSchedule
        {
            BotId = botId,
            OwnerUserId = world.UserA1,
            Trigger = ScheduleTrigger.Email,
            Cron = string.Empty,
            TimeZone = string.Empty,
            Prompt = "Read the invoice.",
            Enabled = false,
            EmailKeyHash = SHA256.HashData(RandomNumberGenerator.GetBytes(24)),
            EmailSenderRule = EmailSenderRule.ListedSenders,
            EmailSenders = ["example.test"],
        };
        session.Db.BotSchedules.Add(email);
        session.Db.RoutineDeliveries.Add(new RoutineDelivery
        {
            ScheduleId = email.Id,
            DeliveryId = "delivered",
            Outcome = RoutineDeliveryOutcome.Started,
            ReceivedAt = DateTimeOffset.UtcNow,
        });
        await session.Commit();
        return email.Id;
    }

    private async Task<Dictionary<Guid, (string Trigger, string Cron, string Rule, string? Hash)>> ReadShapes(
        ScratchDatabase scratch, params Guid[] ids)
    {
        var rows = await Query(
            AdminFor(scratch),
            "SELECT id, trigger, cron, email_sender_rule, encode(email_key_hash, 'hex') FROM bot_schedules WHERE id = ANY(@ids)",
            ("ids", ids));
        Dictionary<Guid, (string Trigger, string Cron, string Rule, string? Hash)> shapes = [];
        foreach (var row in rows)
        {
            var hash = row[4] is DBNull ? null : (string)row[4]!;
            shapes[(Guid)row[0]!] = ((string)row[1]!, (string)row[2]!, (string)row[3]!, hash);
        }

        return shapes;
    }

    private async Task<int> Scalar(ScratchDatabase scratch, string sql) =>
        (int)(await Query(AdminFor(scratch), sql)).Single()[0]!;

    private async Task<List<string>> ReadTriggers(ScratchDatabase scratch) =>
        [.. (await Query(AdminFor(scratch), "SELECT trigger FROM bot_schedules ORDER BY trigger"))
            .Select(row => (string)row[0]!)];

    private async Task<List<string>> ReadColumns(ScratchDatabase scratch) =>
        [.. (await Query(
                AdminFor(scratch),
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'bot_schedules'"))
            .Select(row => (string)row[0]!)];

    /// <summary>The fixture's superuser on the scratch database, which reads across spaces as the tests need.</summary>
    private string AdminFor(ScratchDatabase scratch) =>
        new NpgsqlConnectionStringBuilder(postgres.AdminConnectionString)
        {
            Database = new NpgsqlConnectionStringBuilder(scratch.AppConnectionString).Database,
        }.ConnectionString;

    private static async Task MigrateTo(ScratchDatabase scratch, string target)
    {
        NpgsqlConnection.ClearAllPools();
        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);
        await using var context = new DroverDbContext(options.Options);
        await context.GetService<IMigrator>().MigrateAsync(target, TestContext.Current.CancellationToken);
        NpgsqlConnection.ClearAllPools();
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
