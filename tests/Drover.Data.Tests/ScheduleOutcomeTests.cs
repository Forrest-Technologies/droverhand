namespace Drover.Data.Tests;

/// <summary>
/// What a schedule may record as the last thing that happened when it was due: the check constraint on
/// <c>last_outcome</c> allows every <see cref="ScheduleOutcome"/> and nothing else, and the migration that added the
/// failure outcomes turned off a routine that was on with no next time.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ScheduleOutcomeTests(PostgresFixture postgres)
{
    #region Test Data

    public static TheoryData<ScheduleOutcome> EveryOutcome() => [.. Enum.GetValues<ScheduleOutcome>()];

    #endregion

    #region Check Constraint

    [Theory]
    [MemberData(nameof(EveryOutcome))]
    public async Task The_check_constraint_accepts_each_outcome_a_schedule_can_record(ScheduleOutcome outcome)
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);

        var id = (await SaveSchedules(provider, world, outcome))[0];

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        (await session.Db.BotSchedules.AsNoTracking().SingleAsync(row => row.Id == id, TestContext.Current.CancellationToken))
            .LastOutcome.Should().Be(outcome);
    }

    [Fact]
    public async Task The_check_constraint_refuses_a_word_that_is_no_outcome()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var id = (await SaveSchedules(provider, world, ScheduleOutcome.Started))[0];

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var write = () => session.Db.Database.ExecuteSqlAsync(
            $"UPDATE bot_schedules SET last_outcome = 'turned_into_a_pumpkin' WHERE id = {id}",
            TestContext.Current.CancellationToken);

        (await write.Should().ThrowAsync<PostgresException>()).Which.ConstraintName.Should().Be("ck_bot_schedules_last_outcome");
    }

    #endregion

    #region Migration

    [Fact]
    public async Task A_routine_that_was_on_with_no_next_time_is_off_after_the_migration_and_the_others_are_left_alone()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var ids = await SaveSchedules(provider, world, null, (true, null), (true, DateTimeOffset.UtcNow.AddDays(1)), (false, null));
        await MigrateTo(scratch, "20261205123340_ScheduleSourceThread");
        await MigrateTo(scratch, null);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var rows = await session.Db.BotSchedules.AsNoTracking()
            .Where(row => ids.Contains(row.Id))
            .ToDictionaryAsync(row => row.Id, TestContext.Current.CancellationToken);
        rows[ids[0]].Enabled.Should().BeFalse("it was on and could never fire");
        rows[ids[0]].FailedAttempts.Should().Be(0);
        rows[ids[1]].Enabled.Should().BeTrue("it has a next time");
        rows[ids[2]].Enabled.Should().BeFalse("it was already off");
    }

    #endregion

    #region Private Methods

    private static async Task<List<Guid>> SaveSchedules(
        IServiceProvider provider,
        TenantWorld world,
        ScheduleOutcome? outcome,
        params (bool Enabled, DateTimeOffset? NextRunAt)[] rows)
    {
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        var schedules = (rows.Length is 0 ? [(true, (DateTimeOffset?)DateTimeOffset.UtcNow.AddDays(1))] : rows).Select(row => new BotSchedule
        {
            BotId = bot.Id,
            OwnerUserId = world.UserA1,
            Cron = "0 9 * * *",
            TimeZone = "UTC",
            Prompt = "Brief me.",
            Enabled = row.Enabled,
            NextRunAt = row.NextRunAt,
            LastOutcome = outcome,
        }).ToList();
        session.Db.BotSchedules.AddRange(schedules);
        await session.Commit();
        return [.. schedules.Select(schedule => schedule.Id)];
    }

    private static async Task MigrateTo(ScratchDatabase scratch, string? target)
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
