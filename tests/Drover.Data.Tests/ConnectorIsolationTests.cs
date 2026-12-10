namespace Drover.Data.Tests;

/// <summary>
/// Tenancy, one-person checks, and delete cascades for <c>connectors</c>, <c>connector_jobs</c>, and
/// <c>connector_thread_approvals</c> against real PostgreSQL.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ConnectorIsolationTests(PostgresFixture postgres)
{
    #region Space And Member Isolation

    [Fact]
    public async Task Another_space_sees_and_changes_nothing()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await SeedFullGraph(provider, world.SpaceA, world.UserA1);

        // Control: Space A's owner sees all three rows.
        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            (await CountAll(asA1, seeded)).Should().Be((1L, 1L, 1L));
        }

        // Space B (User B1 and Traveler) sees nothing and changes zero rows in all three tables.
        Guid[] actorsInB = [world.UserB1, world.Traveler];
        foreach (var actor in actorsInB)
        {
            await using var asB = await TenantSession.Open(provider, world.SpaceB, actor);
            (await CountAll(asB, seeded)).Should().Be((0L, 0L, 0L));
            (await UpdateAll(asB, seeded)).Should().Be((0, 0, 0));
            (await DeleteAll(asB, seeded)).Should().Be((0, 0, 0));
        }

        // Rows still exist unchanged for Space A's owner.
        await using var verifyA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        (await CountAll(verifyA1, seeded)).Should().Be((1L, 1L, 1L));
    }

    [Fact]
    public async Task Another_member_sees_and_changes_nothing()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await SeedFullGraph(provider, world.SpaceA, world.UserA1);

        // Control: User A1 sees all three rows.
        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            (await CountAll(asA1, seeded)).Should().Be((1L, 1L, 1L));
        }

        // User A2 in the same space sees nothing and changes zero rows in all three tables.
        await using (var asA2 = await TenantSession.Open(provider, world.SpaceA, world.UserA2))
        {
            (await CountAll(asA2, seeded)).Should().Be((0L, 0L, 0L));
            (await UpdateAll(asA2, seeded)).Should().Be((0, 0, 0));
            (await DeleteAll(asA2, seeded)).Should().Be((0, 0, 0));
        }

        // Rows still exist unchanged for User A1.
        await using var verifyA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        (await CountAll(verifyA1, seeded)).Should().Be((1L, 1L, 1L));
    }

    #endregion

    #region Check Constraints

    [Fact]
    public async Task A_connector_can_never_be_shared()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var seeded = await SeedFullGraph(provider, world.SpaceA, world.UserA1);

        // Prove the check constraints fire directly (bypassing RLS) on both INSERT and UPDATE for every table.
        await using var admin = new NpgsqlConnection(postgres.AdminConnectionString);
        await admin.OpenAsync(TestContext.Current.CancellationToken);

        await AssertCheckViolation(
            admin,
            "ck_connectors_one_person",
            """
            INSERT INTO connectors (id, space_id, audience_user_id, name, platform, credential_stamp)
            VALUES (@id, @space, sys.everyone(), 'shared-laptop', 'linux', @stamp)
            """,
            ("id", Guid.CreateVersion7()),
            ("space", world.SpaceA),
            ("stamp", Guid.CreateVersion7()));

        await AssertCheckViolation(
            admin,
            "ck_connectors_one_person",
            "UPDATE connectors SET audience_user_id = sys.everyone() WHERE id = @id",
            ("id", seeded.ConnectorId));

        await AssertCheckViolation(
            admin,
            "ck_connector_jobs_one_person",
            """
            INSERT INTO connector_jobs (id, space_id, audience_user_id, connector_id, tool_call_id, kind, status)
            VALUES (@id, @space, sys.everyone(), @connector, @call, 'run', 'queued')
            """,
            ("id", Guid.CreateVersion7()),
            ("space", world.SpaceA),
            ("connector", seeded.ConnectorId),
            ("call", Guid.CreateVersion7()));

        await AssertCheckViolation(
            admin,
            "ck_connector_jobs_one_person",
            "UPDATE connector_jobs SET audience_user_id = sys.everyone() WHERE id = @id",
            ("id", seeded.JobId));

        await AssertCheckViolation(
            admin,
            "ck_connector_thread_approvals_one_person",
            """
            INSERT INTO connector_thread_approvals (space_id, audience_user_id, connector_id, thread_id, bot_id, approved_by)
            VALUES (@space, sys.everyone(), @connector, @thread, @bot, @user)
            """,
            ("space", world.SpaceA),
            ("connector", seeded.ConnectorId),
            ("thread", Guid.CreateVersion7()),
            ("bot", Guid.CreateVersion7()),
            ("user", world.UserA1));

        await AssertCheckViolation(
            admin,
            "ck_connector_thread_approvals_one_person",
            """
            UPDATE connector_thread_approvals
            SET audience_user_id = sys.everyone()
            WHERE space_id = @space AND connector_id = @connector AND thread_id = @thread AND bot_id = @bot
            """,
            ("space", world.SpaceA),
            ("connector", seeded.ConnectorId),
            ("thread", seeded.ThreadId),
            ("bot", seeded.BotId));
    }

    #endregion

    #region Approval Scope

    [Fact]
    public async Task A_conversation_holds_one_approval_of_each_scope_and_neither_stands_for_the_other()
    {
        var token = TestContext.Current.CancellationToken;
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var both = await SeedFullGraph(provider, world.SpaceA, world.UserA1);
        var screenOnly = await SeedConnector(provider, world.SpaceA, world.UserA1);
        var screenBot = Guid.CreateVersion7();

        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var connectors = new ConnectorRepository(asA1.Db);
            connectors.AddApproval(Approval(world.UserA1, both.ConnectorId, both.ThreadId, both.BotId, ConnectorApprovalScope.Screen));
            connectors.AddApproval(Approval(world.UserA1, screenOnly, Guid.CreateVersion7(), screenBot, ConnectorApprovalScope.Screen));
            await asA1.Commit();
        }

        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var connectors = new ConnectorRepository(asA1.Db);
            var folder = await connectors.FindApproval(both.ConnectorId, both.ThreadId, both.BotId, ConnectorApprovalScope.Folder, token);
            var screen = await connectors.FindApproval(both.ConnectorId, both.ThreadId, both.BotId, ConnectorApprovalScope.Screen, token);

            folder!.Scope.Should().Be(ConnectorApprovalScope.Folder, "a row written with no scope is a folder approval");
            screen!.Scope.Should().Be(ConnectorApprovalScope.Screen);
            (await connectors.HasFolderApprovalForBot(both.ConnectorId, both.BotId, token)).Should().BeTrue();
            (await connectors.HasFolderApprovalForBot(screenOnly, screenBot, token))
                .Should().BeFalse("an approval of the screen never lets a routine into the folders");
        }

        await using var admin = new NpgsqlConnection(postgres.AdminConnectionString);
        await admin.OpenAsync(token);
        const string Insert =
            """
            INSERT INTO connector_thread_approvals (space_id, audience_user_id, connector_id, thread_id, bot_id, scope, approved_by)
            VALUES (@space, @user, @connector, @thread, @bot, @scope, @user)
            """;
        await AssertCheckViolation(
            admin,
            "ck_connector_thread_approvals_scope",
            Insert,
            ("space", world.SpaceA),
            ("user", world.UserA1),
            ("connector", both.ConnectorId),
            ("thread", both.ThreadId),
            ("bot", both.BotId),
            ("scope", "everything"));

        await using var second = new NpgsqlCommand(Insert, admin);
        second.Parameters.AddWithValue("space", world.SpaceA);
        second.Parameters.AddWithValue("user", world.UserA1);
        second.Parameters.AddWithValue("connector", both.ConnectorId);
        second.Parameters.AddWithValue("thread", both.ThreadId);
        second.Parameters.AddWithValue("bot", both.BotId);
        second.Parameters.AddWithValue("scope", "screen");
        var twice = await FluentActions.Awaiting(() => second.ExecuteNonQueryAsync(token)).Should().ThrowAsync<PostgresException>();
        twice.Which.SqlState.Should().Be(PostgresErrorCodes.UniqueViolation);
        twice.Which.ConstraintName.Should().Be("pk_connector_thread_approvals");
    }

    [Fact]
    public async Task Removing_a_computers_screen_approvals_leaves_its_folder_approvals_and_every_other_persons()
    {
        var token = TestContext.Current.CancellationToken;
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var mine = await SeedFullGraph(provider, world.SpaceA, world.UserA1);
        var theirs = await SeedFullGraph(provider, world.SpaceA, world.UserA2);
        var elsewhere = await SeedFullGraph(provider, world.SpaceB, world.UserB1);

        foreach (var (graph, userId) in new[] { (mine, world.UserA1), (theirs, world.UserA2), (elsewhere, world.UserB1) })
        {
            await using var owner = await TenantSession.Open(provider, graph.SpaceId, userId);
            new ConnectorRepository(owner.Db)
                .AddApproval(Approval(userId, graph.ConnectorId, graph.ThreadId, graph.BotId, ConnectorApprovalScope.Screen));
            await owner.Commit();
        }

        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var connectors = new ConnectorRepository(asA1.Db);

            (await connectors.RemoveScreenApprovals(theirs.ConnectorId, token)).Should().Be(0, "another member's computer is not this person's to change");
            (await connectors.RemoveScreenApprovals(elsewhere.ConnectorId, token)).Should().Be(0, "another space's computer is never reached");
            (await connectors.RemoveScreenApprovals(mine.ConnectorId, token)).Should().Be(1);
            await asA1.Commit();
        }

        (await AdminCountAll(mine)).Should().Be((1L, 1L, 1L), "the folder approval stays");
        (await AdminCountAll(theirs)).Should().Be((1L, 1L, 2L));
        (await AdminCountAll(elsewhere)).Should().Be((1L, 1L, 2L));
    }

    #endregion

    #region Cascades

    [Fact]
    public async Task Removing_a_membership_removes_connectors_jobs_and_approvals()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var departing = await SeedFullGraph(provider, world.SpaceA, world.UserA2);
        var staying = await SeedFullGraph(provider, world.SpaceA, world.UserA1);

        // Remove User A2's membership in Space A.
        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var deleted = await asA1.Execute(
                "DELETE FROM memberships WHERE space_id = @space AND user_id = @user",
                ("space", world.SpaceA),
                ("user", world.UserA2));
            deleted.Should().Be(1);
            await asA1.Commit();
        }

        // Verify via admin connection that the rows are genuinely deleted, not hidden by RLS.
        (await AdminCountAll(departing)).Should().Be((0L, 0L, 0L));
        (await AdminCountAll(staying)).Should().Be((1L, 1L, 1L));
    }

    [Fact]
    public async Task Removing_a_connector_removes_its_jobs_and_approvals()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var removed = await SeedFullGraph(provider, world.SpaceA, world.UserA1, name: "Old laptop");
        var kept = await SeedFullGraph(provider, world.SpaceA, world.UserA1, name: "Workstation");

        await using (var asA1 = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var deleted = await new ConnectorRepository(asA1.Db).Delete(
                removed.ConnectorId,
                TestContext.Current.CancellationToken);
            deleted.Should().Be(1);
            await asA1.Commit();
        }

        (await AdminCountAll(removed)).Should().Be((0L, 0L, 0L));
        (await AdminCountAll(kept)).Should().Be((1L, 1L, 1L));
    }

    #endregion

    #region Private Methods

    private static async Task<ConnectorGraph> SeedFullGraph(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        string? name = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connector = new Connector
        {
            AudienceUserId = userId,
            Name = name ?? $"Laptop {Guid.CreateVersion7():N}",
            Platform = "linux",
            Version = "1.0.0",
            Folders = [new("site", "/home/sam/site")],
            Agents = ["sample-agent"],
            PairedAt = DateTimeOffset.UtcNow,
            LastSeenAt = DateTimeOffset.UtcNow,
        };
        var job = new ConnectorJob
        {
            AudienceUserId = userId,
            ConnectorId = connector.Id,
            ToolCallId = Guid.CreateVersion7(),
            Kind = ConnectorJobKind.Run,
            Request = JsonElement.Parse("""{"command":"echo hi"}"""),
            Status = ConnectorJobStatus.Queued,
        };
        var approval = new ConnectorThreadApproval
        {
            AudienceUserId = userId,
            ConnectorId = connector.Id,
            ThreadId = Guid.CreateVersion7(),
            BotId = Guid.CreateVersion7(),
            ApprovedBy = userId,
            ApprovedShared = false,
        };

        var connectors = new ConnectorRepository(session.Db);
        var jobs = new ConnectorJobRepository(session.Db);
        connectors.Add(connector);
        jobs.Add(job);
        connectors.AddApproval(approval);
        await session.Commit();

        return new ConnectorGraph(spaceId, connector.Id, job.Id, approval.ThreadId, approval.BotId);
    }

    private static async Task<Guid> SeedConnector(IServiceProvider provider, Guid spaceId, Guid userId)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connector = new Connector
        {
            AudienceUserId = userId,
            Name = $"Laptop {Guid.CreateVersion7():N}",
            Platform = "linux",
            PairedAt = DateTimeOffset.UtcNow,
        };
        new ConnectorRepository(session.Db).Add(connector);
        await session.Commit();
        return connector.Id;
    }

    private static ConnectorThreadApproval Approval(Guid userId, Guid connectorId, Guid threadId, Guid botId, ConnectorApprovalScope scope) =>
        new()
        {
            AudienceUserId = userId,
            ConnectorId = connectorId,
            ThreadId = threadId,
            BotId = botId,
            Scope = scope,
            ApprovedBy = userId,
        };

    private static async Task<(long Connectors, long Jobs, long Approvals)> CountAll(
        TenantSession session,
        ConnectorGraph graph)
    {
        var connectors = await session.Count("SELECT count(*) FROM connectors WHERE id = @id", ("id", graph.ConnectorId));
        var jobs = await session.Count("SELECT count(*) FROM connector_jobs WHERE id = @id", ("id", graph.JobId));
        var approvals = await session.Count(
            """
            SELECT count(*) FROM connector_thread_approvals
            WHERE space_id = @space AND connector_id = @connector AND thread_id = @thread AND bot_id = @bot
            """,
            ("space", graph.SpaceId),
            ("connector", graph.ConnectorId),
            ("thread", graph.ThreadId),
            ("bot", graph.BotId));
        return (connectors, jobs, approvals);
    }

    private static async Task<(int Connectors, int Jobs, int Approvals)> UpdateAll(
        TenantSession session,
        ConnectorGraph graph)
    {
        var connectors = await session.Execute(
            "UPDATE connectors SET platform = 'macos' WHERE id = @id",
            ("id", graph.ConnectorId));
        var jobs = await session.Execute(
            "UPDATE connector_jobs SET status = 'claimed' WHERE id = @id",
            ("id", graph.JobId));
        var approvals = await session.Execute(
            """
            UPDATE connector_thread_approvals SET approved_shared = true
            WHERE space_id = @space AND connector_id = @connector AND thread_id = @thread AND bot_id = @bot
            """,
            ("space", graph.SpaceId),
            ("connector", graph.ConnectorId),
            ("thread", graph.ThreadId),
            ("bot", graph.BotId));
        return (connectors, jobs, approvals);
    }

    private static async Task<(int Connectors, int Jobs, int Approvals)> DeleteAll(
        TenantSession session,
        ConnectorGraph graph)
    {
        var jobs = await session.Execute(
            "DELETE FROM connector_jobs WHERE id = @id",
            ("id", graph.JobId));
        var approvals = await session.Execute(
            """
            DELETE FROM connector_thread_approvals
            WHERE space_id = @space AND connector_id = @connector AND thread_id = @thread AND bot_id = @bot
            """,
            ("space", graph.SpaceId),
            ("connector", graph.ConnectorId),
            ("thread", graph.ThreadId),
            ("bot", graph.BotId));
        var connectors = await session.Execute(
            "DELETE FROM connectors WHERE id = @id",
            ("id", graph.ConnectorId));
        return (connectors, jobs, approvals);
    }

    private async Task<(long Connectors, long Jobs, long Approvals)> AdminCountAll(ConnectorGraph graph)
    {
        await using var connection = new NpgsqlConnection(postgres.AdminConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);

        var connectors = await AdminScalar(connection, "SELECT count(*) FROM connectors WHERE id = @id", ("id", graph.ConnectorId));
        var jobs = await AdminScalar(connection, "SELECT count(*) FROM connector_jobs WHERE id = @id", ("id", graph.JobId));
        var approvals = await AdminScalar(
            connection,
            """
            SELECT count(*) FROM connector_thread_approvals
            WHERE space_id = @space AND connector_id = @connector AND thread_id = @thread AND bot_id = @bot
            """,
            ("space", graph.SpaceId),
            ("connector", graph.ConnectorId),
            ("thread", graph.ThreadId),
            ("bot", graph.BotId));
        return (connectors, jobs, approvals);
    }

    private static async Task<long> AdminScalar(
        NpgsqlConnection connection,
        string sql,
        params (string Name, object? Value)[] parameters)
    {
        await using var command = new NpgsqlCommand(sql, connection);
        foreach (var (name, value) in parameters)
        {
            command.Parameters.AddWithValue(name, value ?? DBNull.Value);
        }

        return (long)(await command.ExecuteScalarAsync(TestContext.Current.CancellationToken))!;
    }

    private static async Task AssertCheckViolation(
        NpgsqlConnection connection,
        string expectedConstraint,
        string sql,
        params (string Name, object? Value)[] parameters)
    {
        await using var command = new NpgsqlCommand(sql, connection);
        foreach (var (name, value) in parameters)
        {
            command.Parameters.AddWithValue(name, value ?? DBNull.Value);
        }

        var act = () => command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
        var thrown = await act.Should().ThrowAsync<PostgresException>();
        thrown.Which.SqlState.Should().Be(PostgresErrorCodes.CheckViolation);
        thrown.Which.ConstraintName.Should().Be(expectedConstraint);
    }

    #endregion

    #region Nested Types

    private sealed record ConnectorGraph(Guid SpaceId, Guid ConnectorId, Guid JobId, Guid ThreadId, Guid BotId);

    #endregion
}
