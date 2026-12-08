namespace Drover.Data.Tests;

/// <summary>
/// Constraints and repository operations for <see cref="ConnectorRepository"/> and <see cref="ConnectorJobRepository"/>
/// against real PostgreSQL.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ConnectorRepositoryTests(PostgresFixture postgres)
{
    #region Naming Constraints

    [Fact]
    public async Task Two_names_differing_only_by_case_are_refused()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;

        await using (var first = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            new ConnectorRepository(first.Db).Add(NewPaired(world.UserA1, "Sam's Laptop", now));
            await first.Commit();
        }

        // Same person, same space, same name in different case must be refused by the unique index.
        await using (var duplicate = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            new ConnectorRepository(duplicate.Db).Add(NewPaired(world.UserA1, "sam's laptop", now));
            var save = () => duplicate.Commit();
            var thrown = await save.Should().ThrowAsync<DbUpdateException>();
            var postgresError = thrown.Which.InnerException.Should().BeOfType<PostgresException>().Subject;
            postgresError.SqlState.Should().Be(PostgresErrorCodes.UniqueViolation);
            postgresError.ConstraintName.Should().Be(ConnectorRepository.UniquePairedNameIndex);
        }

        // Another member in the same space may use the same name.
        await using (var otherMember = await TenantSession.Open(provider, world.SpaceA, world.UserA2))
        {
            new ConnectorRepository(otherMember.Db).Add(NewPaired(world.UserA2, "sam's laptop", now));
            await otherMember.Commit();
        }

        // The same person in another space may also use the same name, and unpaired rows do not collide on empty name.
        await using (var inA = await TenantSession.Open(provider, world.SpaceA, world.Traveler))
        {
            var repo = new ConnectorRepository(inA.Db);
            repo.Add(NewPaired(world.Traveler, "Traveler Laptop", now));
            repo.Add(NewUnpaired(world.Traveler, now));
            repo.Add(NewUnpaired(world.Traveler, now));
            await inA.Commit();
        }

        await using var inB = await TenantSession.Open(provider, world.SpaceB, world.Traveler);
        new ConnectorRepository(inB.Db).Add(NewPaired(world.Traveler, "traveler laptop", now));
        await inB.Commit();
    }

    #endregion

    #region Jobs And Approvals

    [Fact]
    public async Task Job_claim_heartbeat_and_completion_hold_the_claim_fence()
    {
        await using var provider = postgres.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var now = DateTimeOffset.UtcNow;
        var connector = NewPaired(world.UserA1, "Desk Mac", now);
        var job = new ConnectorJob
        {
            AudienceUserId = world.UserA1,
            ConnectorId = connector.Id,
            ToolCallId = Guid.CreateVersion7(),
            Kind = ConnectorJobKind.ReadFile,
            Request = JsonElement.Parse("""{"path":"README.md"}"""),
            Status = ConnectorJobStatus.Queued,
            Unattended = false,
            Shared = true,
        };

        await using (var setup = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            new ConnectorRepository(setup.Db).Add(connector);
            new ConnectorJobRepository(setup.Db).Add(job);
            await setup.Commit();
        }

        var claimId = Guid.CreateVersion7();
        var wrongClaimId = Guid.CreateVersion7();

        await using (var work = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var jobs = new ConnectorJobRepository(work.Db);
            (await jobs.CountActive(connector.Id, TestContext.Current.CancellationToken)).Should().Be(1);

            var claimed = await jobs.ClaimNext(connector.Id, claimId, now.AddSeconds(45), TestContext.Current.CancellationToken);
            claimed.Should().NotBeNull();
            claimed!.Id.Should().Be(job.Id);
            claimed.Status.Should().Be(ConnectorJobStatus.Claimed);
            claimed.ClaimId.Should().Be(claimId);
            claimed.Shared.Should().BeTrue();

            (await jobs.ClaimNext(connector.Id, Guid.CreateVersion7(), now.AddSeconds(45), TestContext.Current.CancellationToken))
                .Should().BeNull("a claimed job is never handed out twice");

            (await jobs.TryRenewLease(job.Id, connector.Id, wrongClaimId, now, now.AddSeconds(60), TestContext.Current.CancellationToken))
                .Should().BeFalse("wrong claim id must not renew the lease");
            (await jobs.TryRenewLease(job.Id, connector.Id, claimId, now.AddSeconds(50), now.AddSeconds(90), TestContext.Current.CancellationToken))
                .Should().BeFalse("an expired lease must not renew");
            (await jobs.TryRenewLease(job.Id, connector.Id, claimId, now.AddSeconds(10), now.AddSeconds(55), TestContext.Current.CancellationToken))
                .Should().BeTrue();

            var result = JsonElement.Parse("""{"content":"hello"}""");
            (await jobs.TryComplete(job.Id, connector.Id, wrongClaimId, now.AddSeconds(15), result, TestContext.Current.CancellationToken))
                .Should().BeFalse();
            (await jobs.TryComplete(job.Id, connector.Id, claimId, now.AddSeconds(15), result, TestContext.Current.CancellationToken))
                .Should().BeTrue();

            (await jobs.CountActive(connector.Id, TestContext.Current.CancellationToken)).Should().Be(0);
            (await jobs.Delete(job.Id, TestContext.Current.CancellationToken)).Should().Be(1);
            await work.Commit();
        }
    }

    #endregion

    #region Private Methods

    private static Connector NewPaired(Guid userId, string name, DateTimeOffset now) => new()
    {
        AudienceUserId = userId,
        Name = name,
        Platform = "linux",
        Version = "1.0.0",
        PairedAt = now,
        LastSeenAt = now,
    };

    private static Connector NewUnpaired(Guid userId, DateTimeOffset now) => new()
    {
        AudienceUserId = userId,
        Name = string.Empty,
        Platform = string.Empty,
        PairingCodeHash = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)),
        PairingExpiresAt = now.AddMinutes(10),
    };

    #endregion
}
