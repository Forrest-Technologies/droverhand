namespace Drover.Data.Tests;

/// <summary>
/// <c>sys.claim_due_outreach(at, until, limit)</c> claims the people whose bot is holding something that has come due,
/// across all spaces, each to one caller only, and moves their next outreach moment to the caller's claim. It skips a
/// person whose level is off and one who has paused for today. These tests run in a database of their own, because a
/// claim takes every due row it finds, whoever made it.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class OutreachClaimTests(PostgresFixture postgres)
{
    #region Private Fields

    private const int Callers = 20;

    private const int PeoplePerSpace = 30;

    #endregion

    #region Concurrency

    [Fact]
    public async Task Concurrent_callers_never_claim_the_same_person_twice()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var inA = await Save(provider, world.SpaceA, world.UserA1, PeoplePerSpace, outreach: now.AddMinutes(-1));
        var inB = await Save(provider, world.SpaceB, world.UserB1, PeoplePerSpace, outreach: now.AddMinutes(-1));

        var claimed = (await ClaimAtTheSameTime(scratch.AppConnectionString, now)).SelectMany(wave => wave).ToList();
        claimed.Count.Should().BeGreaterThan(0);
        claimed.Select(due => due.BotId).Should().OnlyHaveUniqueItems("no row may be handed to two callers");

        while (await Claim(scratch.AppConnectionString, now, now.AddMinutes(5), 25) is { Count: > 0 } more)
        {
            claimed.AddRange(more);
        }

        claimed.Select(due => due.BotId).Should().BeEquivalentTo([.. inA, .. inB], "every due row is claimed, and exactly once");
    }

    #endregion

    #region What Is Claimed

    [Fact]
    public async Task A_person_with_something_due_is_claimed_once_and_moved_to_the_claim()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var claimUntil = new DateTimeOffset(now.AddMinutes(5).UtcTicks / 10 * 10, TimeSpan.Zero);
        var due = (await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(-3))).Single();
        var later = (await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(1))).Single();
        await Save(provider, world.SpaceA, world.UserA1, 1, outreach: null);

        var claimed = await Claim(scratch.AppConnectionString, now, claimUntil, 100);
        var again = await Claim(scratch.AppConnectionString, now, claimUntil, 100);

        claimed.Should().Equal(new DueOutreach(world.SpaceA, due, world.UserA1));
        again.Should().BeEmpty("a claimed row is not due again until its claim runs out");
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var stored = await session.Db.BotInitiative.ToDictionaryAsync(row => row.BotId, TestContext.Current.CancellationToken);
        stored[due].NextOutreachAt.Should().Be(claimUntil);
        stored[later].NextOutreachAt.Should().BeCloseTo(now.AddMinutes(1), TimeSpan.FromMilliseconds(1), "only what is due is moved");
        stored[due].NextCheckAt.Should().BeCloseTo(now.AddHours(1), TimeSpan.FromSeconds(30), "the claim never touches the person's change checks");
    }

    [Fact]
    public async Task A_person_with_initiative_off_or_paused_for_today_is_never_claimed()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var on = (await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(-1))).Single();
        await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(-1), level: InitiativeLevel.Off);
        await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(-1), pausedUntil: now.AddHours(3));
        var pauseOver = (await Save(provider, world.SpaceA, world.UserA1, 1, outreach: now.AddMinutes(-1), pausedUntil: now.AddMinutes(-1))).Single();

        var claimed = await Claim(scratch.AppConnectionString, now, now.AddMinutes(5), 100);

        claimed.Select(due => due.BotId).Should().BeEquivalentTo([on, pauseOver]);
    }

    [Fact]
    public async Task A_claim_shorter_than_a_second_or_longer_than_an_hour_or_a_limit_of_zero_claims_nothing()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        await Save(provider, world.SpaceA, world.UserA1, 3, outreach: now.AddMinutes(-1));

        (await Claim(scratch.AppConnectionString, now, now, 10)).Should().BeEmpty();
        (await Claim(scratch.AppConnectionString, now, now.AddHours(2), 10)).Should().BeEmpty("no caller may hold a row back for longer than an hour");
        (await Claim(scratch.AppConnectionString, now, now.AddMinutes(5), 0)).Should().BeEmpty();
        (await Claim(scratch.AppConnectionString, now, now.AddMinutes(5), 2)).Should().HaveCount(2);
    }

    [Fact]
    public async Task A_moment_far_from_the_database_clock_claims_nothing_and_moves_nothing()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var due = await Save(provider, world.SpaceA, world.UserA1, 2, outreach: now.AddYears(-1));

        var tenYearsAhead = await Claim(scratch.AppConnectionString, now.AddYears(10), now.AddYears(10).AddMinutes(5), 10);
        var minutesAhead = await Claim(scratch.AppConnectionString, now.AddMinutes(5), now.AddMinutes(10), 10);
        var hoursBehind = await Claim(scratch.AppConnectionString, now.AddHours(-2), now.AddMinutes(5), 10);
        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            (await session.Db.BotInitiative.Select(row => row.NextOutreachAt).ToListAsync(TestContext.Current.CancellationToken))
                .Should().OnlyContain(next => next < now, "a refused claim moves nothing");
        }

        var honest = await Claim(scratch.AppConnectionString, now, now.AddMinutes(5), 10);

        tenYearsAhead.Should().BeEmpty("a caller cannot claim, and so push back, rows by naming a moment in the future");
        minutesAhead.Should().BeEmpty();
        hoursBehind.Should().BeEmpty();
        honest.Select(entry => entry.BotId).Should().BeEquivalentTo(due);
    }

    [Fact]
    public async Task The_claim_returns_ids_and_nothing_else()
    {
        var columns = await Query(
            postgres.AdminConnectionString,
            """
            SELECT array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_proc p, unnest(p.proargnames, p.proargmodes) WITH ORDINALITY a(attname, mode, attnum)
            WHERE p.pronamespace = 'sys'::regnamespace AND p.proname = 'claim_due_outreach' AND a.mode = 't'
            """);

        ((string[])columns.Single()[0]!).Should().Equal("space_id", "bot_id", "audience_user_id");
    }

    [Fact]
    public async Task A_tenant_scope_cannot_read_what_another_spaces_person_is_holding()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var inB = (await Save(provider, world.SpaceB, world.UserB1, 1, outreach: now.AddMinutes(-1))).Single();

        List<DueOutreach> claimed;
        await using (var bypass = await TenantSession.Open(provider, null, null))
        {
            claimed = await new OutreachRepository(bypass.Db).ClaimDue(now, now.AddMinutes(5), 10, TestContext.Current.CancellationToken);
            await bypass.Commit();
        }

        claimed.Should().ContainSingle().Which.Should().Be(new DueOutreach(world.SpaceB, inB, world.UserB1));
        await using var inA = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        (await inA.Db.BotInitiative.CountAsync(TestContext.Current.CancellationToken)).Should().Be(0, "space A's scope never sees space B's rows");
    }

    #endregion

    #region Test Data And Calls

    private static async Task<List<Guid>> Save(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        int count,
        DateTimeOffset? outreach,
        InitiativeLevel level = InitiativeLevel.Draft,
        DateTimeOffset? pausedUntil = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        session.Db.ModelConnections.Add(connection);
        List<BotInitiative> rows = [];

        for (var index = 0; index < count; index++)
        {
            var bot = CoreRows.NewBot(connection);
            CoreRows.AddBot(session.Db, bot, []);
            rows.Add(new BotInitiative
            {
                BotId = bot.Id,
                AudienceUserId = userId,
                Level = level,
                NextCheckAt = DateTimeOffset.UtcNow + TimeSpan.FromHours(1),
                NextOutreachAt = outreach,
                PausedUntil = pausedUntil,
                UpdatedAt = DateTimeOffset.UtcNow,
            });
        }

        session.Db.BotInitiative.AddRange(rows);
        await session.Commit();
        return [.. rows.Select(row => row.BotId)];
    }

    /// <summary>Opens every connection first and then lets all callers go at once, so their statements overlap.</summary>
    private static async Task<List<List<DueOutreach>>> ClaimAtTheSameTime(string connectionString, DateTimeOffset now)
    {
        var ready = new TaskCompletionSource();
        var go = new TaskCompletionSource();
        var waiting = 0;

        var callers = Enumerable.Range(0, Callers).Select(_ => Task.Run(async () =>
        {
            await using var connection = new NpgsqlConnection(connectionString);
            await connection.OpenAsync();

            if (Interlocked.Increment(ref waiting) == Callers)
            {
                ready.SetResult();
            }

            await go.Task;
            return await Claim(connection, now, now.AddMinutes(5), 5);
        })).ToList();

        await ready.Task;
        go.SetResult();
        return [.. await Task.WhenAll(callers)];
    }

    private static async Task<List<DueOutreach>> Claim(string connectionString, DateTimeOffset now, DateTimeOffset until, int limit)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        return await Claim(connection, now, until, limit);
    }

    private static async Task<List<DueOutreach>> Claim(NpgsqlConnection connection, DateTimeOffset now, DateTimeOffset until, int limit)
    {
        await using var command = new NpgsqlCommand(
            "SELECT space_id, bot_id, audience_user_id FROM sys.claim_due_outreach(@now, @until, @limit)",
            connection);
        command.Parameters.AddWithValue("now", now);
        command.Parameters.AddWithValue("until", until);
        command.Parameters.AddWithValue("limit", limit);
        await using var reader = await command.ExecuteReaderAsync();
        List<DueOutreach> claimed = [];

        while (await reader.ReadAsync())
        {
            claimed.Add(new DueOutreach(reader.GetGuid(0), reader.GetGuid(1), reader.GetGuid(2)));
        }

        return claimed;
    }

    private static async Task<List<object?[]>> Query(string connectionString, string sql)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(sql, connection);
        await using var reader = await command.ExecuteReaderAsync();
        var rows = new List<object?[]>();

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
