namespace Drover.Data.Tests;

[Collection(PostgresFixtureDefinition.Name)]
public sealed class RoutineDeliveryTests(PostgresFixture postgres, IsolationFixture isolation) : IClassFixture<IsolationFixture>
{
    #region Replay Keys

    [Fact]
    public async Task A_delivery_id_and_a_signed_body_hash_each_identify_one_delivery_per_routine()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleId = await SaveSchedule(provider, world.SpaceA, world.UserA1);
        var signedBodyHash = new string('a', 64);
        await SaveDelivery(provider, world.SpaceA, world.UserA1, scheduleId, "delivery-one", signedBodyHash);

        var duplicateId = () => SaveDelivery(
            provider,
            world.SpaceA,
            world.UserA1,
            scheduleId,
            "delivery-one",
            new string('b', 64));
        var duplicateBody = () => SaveDelivery(
            provider,
            world.SpaceA,
            world.UserA1,
            scheduleId,
            "delivery-two",
            signedBodyHash);

        (await duplicateId.Should().ThrowAsync<DbUpdateException>())
            .Which.InnerException.Should().BeOfType<PostgresException>()
            .Which.ConstraintName.Should().Be("ix_routine_deliveries_space_id_schedule_id_delivery_id");
        (await duplicateBody.Should().ThrowAsync<DbUpdateException>())
            .Which.InnerException.Should().BeOfType<PostgresException>()
            .Which.ConstraintName.Should().Be("ix_routine_deliveries_space_id_schedule_id_signed_body_hash");
    }

    [Fact]
    public async Task Downgrade_keeps_stopped_routines_disabled_and_preserves_capped_replay_keys()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleId = await SaveSchedule(provider, world.SpaceA, world.UserA1);
        var cancellationToken = TestContext.Current.CancellationToken;
        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var schedule = await session.Db.BotSchedules.SingleAsync(row => row.Id == scheduleId, cancellationToken);
            schedule.Trigger = ScheduleTrigger.Call;
            schedule.Cron = string.Empty;
            schedule.TimeZone = string.Empty;
            schedule.NextRunAt = null;
            schedule.CallKey = Guid.NewGuid().ToString("N");
            schedule.CallSecretHash = RandomNumberGenerator.GetBytes(32);
            schedule.AcceptingCalls = false;
            session.Db.RoutineDeliveries.AddRange([
                new RoutineDelivery { ScheduleId = scheduleId, DeliveryId = "capped", Outcome = RoutineDeliveryOutcome.Capped },
                new RoutineDelivery { ScheduleId = scheduleId, DeliveryId = "capped", Outcome = RoutineDeliveryOutcome.Repeated },
                new RoutineDelivery { ScheduleId = scheduleId, Outcome = RoutineDeliveryOutcome.Refused },
            ]);
            await session.Commit();
        }

        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);
        await using (var context = new DroverDbContext(options.Options))
        {
            var migrator = context.GetService<IMigrator>();
            await migrator.MigrateAsync("20261208120000_RoutineSignedDeliveries", cancellationToken);
            await migrator.MigrateAsync("20261208130000_RoutineTriggerControls", cancellationToken);
        }

        await using var upgraded = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var after = await upgraded.Db.BotSchedules.AsNoTracking().SingleAsync(row => row.Id == scheduleId, cancellationToken);
        after.Enabled.Should().BeFalse();
        var retained = await upgraded.Db.RoutineDeliveries.AsNoTracking().ToListAsync(cancellationToken);
        retained.Should().ContainSingle().Which.Should().Match<RoutineDelivery>(
            row => row.DeliveryId == "capped" && row.Outcome == RoutineDeliveryOutcome.RateLimited);
    }


    #endregion

    #region Space Boundary

    [Theory]
    [InlineData("bot_schedules")]
    [InlineData("routine_deliveries")]
    public Task The_isolation_seeder_exercises_every_parent(string table) =>
        SpaceChecks.CannotReferenceAnotherSpacesParent(isolation.For(table), table);

    [Fact]
    public async Task A_delivery_cannot_name_another_spaces_routine()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleInB = await SaveSchedule(provider, world.SpaceB, world.UserB1);

        var crossSpace = () => SaveDelivery(
            provider,
            world.SpaceA,
            world.UserA1,
            scheduleInB,
            "delivery-one",
            null);

        (await crossSpace.Should().ThrowAsync<DbUpdateException>())
            .Which.InnerException.Should().BeOfType<PostgresException>()
            .Which.ConstraintName.Should().Be("fk_routine_deliveries_bot_schedules_space_id_schedule_id");
    }

    [Fact]
    public async Task A_space_routine_cannot_reference_a_private_signing_secret()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var secret = new Secret
        {
            AudienceUserId = world.UserA1,
            CreatedByUserId = world.UserA1,
            Kind = SecretKind.RoutineCallSigning,
            Ciphertext = RandomNumberGenerator.GetBytes(32),
        };
        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            session.Db.Secrets.Add(secret);
            await session.Commit();
        }

        var privateReference = () => SaveSchedule(provider, world.SpaceA, world.UserA1, secret.Id);
        (await privateReference.Should().ThrowAsync<DbUpdateException>())
            .Which.InnerException.Should().BeOfType<PostgresException>()
            .Which.ConstraintName.Should().Be("fk_bot_schedules_secrets_call_signing_secret");
    }

    #endregion

    #region Private Methods

    private static async Task<Guid> SaveSchedule(IServiceProvider provider, Guid spaceId, Guid userId, Guid? signingSecretId = null)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        var bot = CoreRows.NewBot(connection);
        var schedule = new BotSchedule
        {
            BotId = bot.Id,
            OwnerUserId = userId,
            Cron = signingSecretId is null ? "0 9 * * *" : string.Empty,
            TimeZone = signingSecretId is null ? "UTC" : string.Empty,
            Prompt = "Brief me.",
            NextRunAt = signingSecretId is null ? DateTimeOffset.UtcNow.AddDays(1) : null,
            Trigger = signingSecretId is null ? ScheduleTrigger.Time : ScheduleTrigger.Call,
            CallKey = signingSecretId?.ToString("N"),
            CallSigningSecretId = signingSecretId,
            CallAuthJson = signingSecretId is null ? null : "{}",
        };
        session.Db.ModelConnections.Add(connection);
        CoreRows.AddBot(session.Db, bot, []);
        session.Db.BotSchedules.Add(schedule);
        await session.Commit();
        return schedule.Id;
    }

    private static async Task SaveDelivery(
        IServiceProvider provider,
        Guid spaceId,
        Guid userId,
        Guid scheduleId,
        string deliveryId,
        string? signedBodyHash)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        session.Db.RoutineDeliveries.Add(new RoutineDelivery
        {
            ScheduleId = scheduleId,
            DeliveryId = deliveryId,
            SignedBodyHash = signedBodyHash,
            Outcome = RoutineDeliveryOutcome.Started,
        });
        await session.Commit();
    }

    #endregion
}
