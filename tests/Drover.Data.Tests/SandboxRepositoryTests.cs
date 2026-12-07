namespace Drover.Data.Tests;

/// <summary>
/// Sandbox rows: one live row per owner bot, enforced by the database so two first uses at once make one sandbox,
/// and the bot's path that decides which sandbox it works in.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class SandboxRepositoryTests(PostgresFixture postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_second_live_sandbox_for_the_same_owner_is_refused_and_recognized_as_such()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world);
        await AddSandbox(provider, world, bot.Id, SandboxState.Creating);

        var second = () => AddSandbox(provider, world, bot.Id, SandboxState.Running);

        var thrown = await second.Should().ThrowAsync<DbUpdateException>();
        SandboxRepository.IsAlreadyLive(thrown.Which).Should().BeTrue();
    }

    [Fact]
    public async Task A_retired_or_destroyed_sandbox_leaves_room_for_a_new_live_one_and_is_not_found_as_live()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world);
        await AddSandbox(provider, world, bot.Id, SandboxState.Destroyed);
        await AddSandbox(provider, world, bot.Id, SandboxState.Retiring);
        var live = await AddSandbox(provider, world, bot.Id, SandboxState.Paused);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var found = await new SandboxRepository(session.Db).FindLiveForOwner(bot.Id, TestContext.Current.CancellationToken);

        found!.Id.Should().Be(live);
    }

    [Fact]
    public async Task The_same_owner_id_in_another_space_does_not_count_and_is_not_seen()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world);
        await AddSandbox(provider, world, bot.Id, SandboxState.Running);

        await using var session = await TenantSession.Open(provider, world.SpaceB, world.UserB1);
        var seen = await new SandboxRepository(session.Db).FindLiveForOwner(bot.Id, TestContext.Current.CancellationToken);

        seen.Should().BeNull();
    }

    [Fact]
    public async Task Retiring_takes_the_live_sandbox_out_of_use_and_it_is_due_from_the_time_given()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world);
        var live = await AddSandbox(provider, world, bot.Id, SandboxState.Paused);
        var at = new DateTimeOffset(2026, 11, 14, 12, 0, 0, TimeSpan.Zero);

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            (await new SandboxRepository(session.Db).RetireLiveForOwner(bot.Id, at, TestContext.Current.CancellationToken)).Should().BeTrue();
            await session.Commit();
        }

        await using var check = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var sandboxes = new SandboxRepository(check.Db);
        (await sandboxes.FindLiveForOwner(bot.Id, TestContext.Current.CancellationToken)).Should().BeNull("the next use makes a new one");
        (await sandboxes.ListDueForOwner(bot.Id, at.AddSeconds(-1), TestContext.Current.CancellationToken)).Should().BeEmpty();
        (await sandboxes.ListDueForOwner(bot.Id, at, TestContext.Current.CancellationToken)).Select(row => row.Id).Should().Equal(live);
        (await sandboxes.RetireLiveForOwner(bot.Id, at, TestContext.Current.CancellationToken)).Should().BeFalse("nothing is live any more");
    }

    [Fact]
    public async Task Another_space_cannot_retire_a_sandbox_or_see_it_due()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var bot = await SaveBot(provider, world);
        await AddSandbox(provider, world, bot.Id, SandboxState.Running);
        var at = DateTimeOffset.UnixEpoch;

        await using (var other = await TenantSession.Open(provider, world.SpaceB, world.UserB1))
        {
            (await new SandboxRepository(other.Db).RetireLiveForOwner(bot.Id, at, TestContext.Current.CancellationToken)).Should().BeFalse();
            await other.Commit();
        }

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        (await new SandboxRepository(session.Db).FindLiveForOwner(bot.Id, TestContext.Current.CancellationToken)).Should().NotBeNull();
    }

    [Fact]
    public async Task A_bots_sandbox_path_runs_from_itself_up_and_leaves_out_removed_bots()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var connection = CoreRows.NewConnection();
        session.Db.ModelConnections.Add(connection);
        var top = CoreRows.NewBot(connection);
        top.SandboxPolicy = SandboxPolicy.Subtree;
        var middle = CoreRows.NewBot(connection, top);
        middle.Status = BotStatus.Removed;
        var bottom = CoreRows.NewBot(connection, middle);
        bottom.SandboxPolicy = SandboxPolicy.Private;
        CoreRows.AddBot(session.Db, top, []);
        CoreRows.AddBot(session.Db, middle, [top]);
        CoreRows.AddBot(session.Db, bottom, [middle, top]);
        await session.Db.SaveChangesAsync(TestContext.Current.CancellationToken);

        var path = await new BotRepository(session.Db).ListSandboxPath(bottom.Id, TestContext.Current.CancellationToken);

        path.Should().Equal(new SandboxPathEntry(bottom.Id, 0, SandboxPolicy.Private), new SandboxPathEntry(top.Id, 2, SandboxPolicy.Subtree));
    }

    [Fact]
    public async Task Live_owners_among_a_set_of_bots_are_listed_and_another_spaces_are_not()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var running = await SaveBot(provider, world);
        var paused = await SaveBot(provider, world);
        var creating = await SaveBot(provider, world);
        var retired = await SaveBot(provider, world);
        var none = await SaveBot(provider, world);
        var elsewhere = await SaveBot(provider, world.SpaceB, world.UserB1);
        await AddSandbox(provider, world, running.Id, SandboxState.Running);
        await AddSandbox(provider, world, paused.Id, SandboxState.Paused);
        await AddSandbox(provider, world, creating.Id, SandboxState.Creating);
        await AddSandbox(provider, world, retired.Id, SandboxState.Retiring, DateTimeOffset.UtcNow);
        await AddSandbox(provider, world, retired.Id, SandboxState.Destroyed);
        await AddSandbox(provider, world.SpaceB, world.UserB1, elsewhere.Id, SandboxState.Running);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var owners = await new SandboxRepository(session.Db).ListLiveOwners(
            [running.Id, paused.Id, creating.Id, retired.Id, none.Id, elsewhere.Id], TestContext.Current.CancellationToken);

        owners.Should().BeEquivalentTo([running.Id, paused.Id, creating.Id], "a retired, destroyed or missing sandbox is not live, and another space's is not seen");
    }

    [Fact]
    public async Task Only_a_retiring_sandbox_that_is_due_counts_as_being_replaced()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var kept = await SaveBot(provider, world);
        var due = await SaveBot(provider, world);
        var now = new DateTimeOffset(2026, 12, 7, 12, 0, 0, TimeSpan.Zero);
        await AddSandbox(provider, world, kept.Id, SandboxState.Retiring, now.AddDays(7));
        await AddSandbox(provider, world, due.Id, SandboxState.Retiring, now);

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var sandboxes = new SandboxRepository(session.Db);

        (await sandboxes.HasDueRetiringForOwner(kept.Id, now, TestContext.Current.CancellationToken)).Should().BeFalse("it is kept for its retention");
        (await sandboxes.HasDueRetiringForOwner(due.Id, now, TestContext.Current.CancellationToken)).Should().BeTrue();
        (await sandboxes.HasDueRetiringForOwner(kept.Id, now.AddDays(7), TestContext.Current.CancellationToken)).Should().BeTrue("its retention is over");
    }

    #endregion

    #region Private Methods

    private static Task<Bot> SaveBot(IServiceProvider provider, TenantWorld world) => SaveBot(provider, world.SpaceA, world.UserA1);

    private static async Task<Bot> SaveBot(IServiceProvider provider, Guid spaceId, Guid userId)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        await session.Commit();
        return bot;
    }

    private static Task<Guid> AddSandbox(IServiceProvider provider, TenantWorld world, Guid ownerBotId, SandboxState state, DateTimeOffset? retireAfter = null) =>
        AddSandbox(provider, world.SpaceA, world.UserA1, ownerBotId, state, retireAfter);

    private static async Task<Guid> AddSandbox(
        IServiceProvider provider, Guid spaceId, Guid userId, Guid ownerBotId, SandboxState state, DateTimeOffset? retireAfter = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var sandbox = new Sandbox
        {
            OwnerBotId = ownerBotId,
            Provider = "test",
            ProviderSandboxId = $"sbx{Guid.NewGuid():N}",
            State = state,
            RetireAfter = retireAfter,
        };
        new SandboxRepository(session.Db).Add(sandbox);
        await session.Commit();
        return sandbox.Id;
    }

    #endregion
}
