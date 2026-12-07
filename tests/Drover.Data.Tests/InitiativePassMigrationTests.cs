namespace Drover.Data.Tests;

/// <summary>
/// People who set initiative up before planning passes have no next check and no brief time, and <c>sys.claim_due_initiative</c>
/// never claims a row with none. The migration gives each of them a first check one interval from now, so they get passes
/// without saving their settings again.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class InitiativePassMigrationTests(PostgresFixture postgres)
{
    #region Private Fields

    private const string Before = "20261202200000_MessageReactions";

    private const string Migration = "20261203090000_InitiativePasses";

    private const string Zone = "Pacific/Auckland";

    #endregion

    #region Tests

    [Fact]
    public async Task A_draft_level_row_from_before_is_claimed_once_the_check_interval_has_passed()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var draft = (await Save(provider, world, InitiativeLevel.Draft)).Single();
        await MigrateTo(scratch, Before);
        var migratedAt = DateTimeOffset.UtcNow;
        await MigrateTo(scratch, Migration);

        var stored = await NextCheck(scratch, draft);
        stored.Should().BeCloseTo(migratedAt + TimeSpan.FromMinutes(15), TimeSpan.FromMinutes(1), "the first check is one interval away");
        (await Claim(scratch.AppConnectionString, DateTimeOffset.UtcNow)).Should().BeEmpty("the interval has not passed");

        await Run(scratch, "UPDATE bot_initiative SET next_check_at = next_check_at - interval '16 minutes'");

        (await Claim(scratch.AppConnectionString, DateTimeOffset.UtcNow)).Should().ContainSingle().Which.Should().Be(
            new DueInitiative(world.SpaceA, draft, world.UserA1, false));
    }

    [Fact]
    public async Task A_person_who_chose_a_zone_gets_a_brief_time_on_a_weekday_and_one_who_never_saved_keeps_none()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var inZone = (await Save(provider, world, InitiativeLevel.Suggest, Zone)).Single();
        var inUtc = (await Save(provider, world, InitiativeLevel.Draft)).Single();
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        var brief = await NextBrief(scratch, inZone);
        var local = TimeZoneInfo.ConvertTime(brief!.Value, TimeZoneInfo.FindSystemTimeZoneById(Zone));
        brief.Should().BeAfter(DateTimeOffset.UtcNow).And.BeBefore(DateTimeOffset.UtcNow.AddDays(8));
        local.TimeOfDay.Should().Be(new TimeSpan(8, 0, 0), "the person's brief time is in their own zone");
        local.DayOfWeek.Should().NotBe(DayOfWeek.Saturday).And.NotBe(DayOfWeek.Sunday);
        (await NextBrief(scratch, inUtc)).Should().BeNull("a row counting its days in UTC with no brief time is the one the person has not saved");
        (await NextCheck(scratch, inUtc)).Should().NotBeNull("every person with initiative on gets a first check");
    }

    [Fact]
    public async Task A_person_with_initiative_off_is_left_alone()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var off = (await Save(provider, world, InitiativeLevel.Off, Zone)).Single();
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        (await NextCheck(scratch, off)).Should().BeNull();
        (await NextBrief(scratch, off)).Should().BeNull();
    }

    #endregion

    #region Private Methods

    /// <summary>A person's settings as part 1 left them: no next check and no brief time.</summary>
    private static async Task<List<Guid>> Save(IServiceProvider provider, TenantWorld world, InitiativeLevel level, string? zone = null)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = CoreRows.NewConnection();
        session.Db.ModelConnections.Add(connection);
        var bot = CoreRows.NewBot(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var row = new BotInitiative
        {
            BotId = bot.Id,
            AudienceUserId = world.UserA1,
            Level = level,
            UpdatedAt = DateTimeOffset.UtcNow,
        };

        if (zone is not null)
        {
            row.QuietHours = row.QuietHours with { TimeZone = zone };
        }

        session.Db.BotInitiative.Add(row);
        await session.Commit();
        return [bot.Id];
    }

    private static async Task<DateTimeOffset?> NextCheck(ScratchDatabase scratch, Guid botId) => await Read(scratch, "next_check_at", botId);

    private static async Task<DateTimeOffset?> NextBrief(ScratchDatabase scratch, Guid botId) => await Read(scratch, "next_brief_at", botId);

    private static async Task<DateTimeOffset?> Read(ScratchDatabase scratch, string column, Guid botId)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Execute(connection, transaction, "ALTER TABLE bot_initiative NO FORCE ROW LEVEL SECURITY");
        await using var command = new NpgsqlCommand($"SELECT {column} FROM bot_initiative WHERE bot_id = @id", connection, transaction);
        command.Parameters.AddWithValue("id", botId);
        var value = await command.ExecuteScalarAsync(TestContext.Current.CancellationToken);
        await Execute(connection, transaction, "ALTER TABLE bot_initiative FORCE ROW LEVEL SECURITY");
        await transaction.CommitAsync(TestContext.Current.CancellationToken);
        return value is DateTime time ? new DateTimeOffset(time) : null;
    }

    private static async Task Run(ScratchDatabase scratch, string sql)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Execute(connection, transaction, "ALTER TABLE bot_initiative NO FORCE ROW LEVEL SECURITY");
        await Execute(connection, transaction, sql);
        await Execute(connection, transaction, "ALTER TABLE bot_initiative FORCE ROW LEVEL SECURITY");
        await transaction.CommitAsync(TestContext.Current.CancellationToken);
    }

    private static async Task Execute(NpgsqlConnection connection, NpgsqlTransaction transaction, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection, transaction);
        await command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
    }

    private static async Task<List<DueInitiative>> Claim(string connectionString, DateTimeOffset now)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT space_id, bot_id, audience_user_id, brief_due FROM sys.claim_due_initiative(@now, @until, 100)",
            connection);
        command.Parameters.AddWithValue("now", now);
        command.Parameters.AddWithValue("until", now.AddMinutes(5));
        await using var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken);
        List<DueInitiative> claimed = [];

        while (await reader.ReadAsync(TestContext.Current.CancellationToken))
        {
            claimed.Add(new DueInitiative(reader.GetGuid(0), reader.GetGuid(1), reader.GetGuid(2), reader.GetBoolean(3)));
        }

        return claimed;
    }

    private static async Task MigrateTo(ScratchDatabase scratch, string target)
    {
        NpgsqlConnection.ClearAllPools();
        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);
        await using var context = new DroverDbContext(options.Options);
        await context.GetService<IMigrator>().MigrateAsync(target, TestContext.Current.CancellationToken);
        NpgsqlConnection.ClearAllPools();
    }

    #endregion
}
