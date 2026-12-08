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
    public async Task A_key_lookup_uses_the_partial_delivery_index()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleId = await SaveSchedule(provider, world.SpaceA, world.UserA1);
        await SaveDelivery(provider, world.SpaceA, world.UserA1, scheduleId, "delivery-one", new string('a', 64));

        await using var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var indexes = session.Db.Model.FindEntityType(typeof(RoutineDelivery))!.GetIndexes();
        indexes.Single(index => index.GetDatabaseName() == "ix_routine_deliveries_space_id_schedule_id_delivery_id")
            .GetFilter().Should().Be($"delivery_id IS NOT NULL AND {RoutineDelivery.KeyOutcomes}");
        indexes.Single(index => index.GetDatabaseName() == "ix_routine_deliveries_space_id_schedule_id_signed_body_hash")
            .GetFilter().Should().Be($"signed_body_hash IS NOT NULL AND {RoutineDelivery.KeyOutcomes}");

        var byId = RoutineDeliveryKeys.ByDeliveryId(
            session.Db.RoutineDeliveries, world.SpaceA, scheduleId, "delivery-one");
        (await byId.SingleAsync(TestContext.Current.CancellationToken)).DeliveryId.Should().Be("delivery-one");
        var idSql = byId.ToQueryString();
        idSql.Should().Contain("delivery_id IS NOT NULL").And.Contain("'started'").And.Contain("'filtered'");
        (await Explain(session.Db, WithLiteralParameters(idSql)))
            .Should().Contain("ix_routine_deliveries_space_id_schedule_id_delivery_id");

        var byHash = RoutineDeliveryKeys.BySignedBody(
            session.Db.RoutineDeliveries, world.SpaceA, scheduleId, new string('a', 64));
        (await byHash.SingleAsync(TestContext.Current.CancellationToken)).SignedBodyHash.Should().Be(new string('a', 64));
        var hashSql = byHash.ToQueryString();
        hashSql.Should().Contain("signed_body_hash IS NOT NULL").And.Contain("'started'").And.Contain("'filtered'");
        (await Explain(session.Db, WithLiteralParameters(hashSql)))
            .Should().Contain("ix_routine_deliveries_space_id_schedule_id_signed_body_hash");
    }

    [Fact]
    public async Task A_log_trim_uses_the_partial_log_index()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleId = await SaveSchedule(provider, world.SpaceA, world.UserA1);
        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            session.Db.RoutineDeliveries.Add(new RoutineDelivery
            {
                ScheduleId = scheduleId,
                DeliveryId = "refused",
                Outcome = RoutineDeliveryOutcome.Refused,
            });
            await session.Commit();
        }

        await using var check = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        check.Db.Model.FindEntityType(typeof(RoutineDelivery))!.GetIndexes()
            .Single(index => index.GetDatabaseName() == "ix_routine_deliveries_log")
            .GetFilter().Should().Be(RoutineDelivery.LogOutcomes);
        var logs = check.Db.RoutineDeliveries.Where(row => row.SpaceId == world.SpaceA && row.ScheduleId == scheduleId
            && (row.Outcome == RoutineDeliveryOutcome.Refused
                || row.Outcome == RoutineDeliveryOutcome.Capped
                || row.Outcome == RoutineDeliveryOutcome.RateLimited))
            .OrderBy(row => row.ReceivedAt).ThenBy(row => row.Id);
        var sql = logs.ToQueryString();
        sql.Should().Contain("'refused'").And.Contain("'capped'").And.Contain("'rate_limited'");
        (await Explain(check.Db, WithLiteralParameters(sql)))
            .Should().Contain("ix_routine_deliveries_log");
    }

    [Fact]
    public async Task A_rate_limited_body_from_before_can_be_accepted_again_and_downgraded()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var scheduleId = await SaveSchedule(provider, world.SpaceA, world.UserA1);
        var hash = new string('c', 64);
        var cancellationToken = TestContext.Current.CancellationToken;
        var options = new DbContextOptionsBuilder<DroverDbContext>();
        options.UseDroverNpgsql(scratch.OwnerConnectionString);

        await using (var context = new DroverDbContext(options.Options))
        {
            var migrator = context.GetService<IMigrator>();
            await migrator.MigrateAsync("20261208120000_RoutineSignedDeliveries", cancellationToken);
            await context.Database.ExecuteSqlRawAsync(
                "ALTER TABLE routine_deliveries NO FORCE ROW LEVEL SECURITY",
                cancellationToken);
            await context.Database.ExecuteSqlRawAsync(
                """
                INSERT INTO routine_deliveries (id, space_id, schedule_id, delivery_id, signed_body_hash, outcome)
                VALUES ({0}, {1}, {2}, 'old', {3}, 'rate_limited')
                """,
                [Guid.CreateVersion7(), world.SpaceA, scheduleId, hash],
                cancellationToken);
            await context.Database.ExecuteSqlRawAsync(
                "ALTER TABLE routine_deliveries FORCE ROW LEVEL SECURITY",
                cancellationToken);
            await migrator.MigrateAsync("20261208130000_RoutineTriggerControls", cancellationToken);
        }

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            var limited = await session.Db.RoutineDeliveries.SingleAsync(row => row.DeliveryId == "old", cancellationToken);
            limited.Outcome.Should().Be(RoutineDeliveryOutcome.RateLimited);
            limited.SignedBodyHash.Should().BeNull();
            session.Db.RoutineDeliveries.Add(new RoutineDelivery
            {
                ScheduleId = scheduleId,
                DeliveryId = "retry",
                SignedBodyHash = hash,
                Outcome = RoutineDeliveryOutcome.Started,
            });
            await session.Commit();
        }

        await using (var session = await TenantSession.Open(provider, world.SpaceA, world.UserA1))
        {
            (await RoutineDeliveryKeys.BySignedBody(session.Db.RoutineDeliveries, world.SpaceA, scheduleId, hash)
                .SingleAsync(cancellationToken)).DeliveryId.Should().Be("retry");
        }

        await using (var context = new DroverDbContext(options.Options))
        {
            await context.GetService<IMigrator>().MigrateAsync("20261208120000_RoutineSignedDeliveries", cancellationToken);
        }

        await using var after = await TenantSession.Open(provider, world.SpaceA, world.UserA1);
        var rows = await ReadLegacyDeliveries(after.Db);
        rows.Should().ContainSingle(row => row.DeliveryId == "retry" && row.Outcome == "started" && row.Hash == hash);
        rows.Should().ContainSingle(row => row.DeliveryId == "old" && row.Outcome == "rate_limited" && row.Hash == null);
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
                new RoutineDelivery { ScheduleId = scheduleId, DeliveryId = "capped", Outcome = RoutineDeliveryOutcome.Capped },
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
            // Back to the newest shape, which the model now reads, before the rows are read again.
            await migrator.MigrateAsync(cancellationToken: cancellationToken);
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

    private static string WithLiteralParameters(string sql)
    {
        var lines = sql.Split('\n');
        var parameters = new List<(string Name, string Value)>();
        var query = new System.Text.StringBuilder();
        foreach (var line in lines)
        {
            if (line.StartsWith("-- @", StringComparison.Ordinal))
            {
                var eq = line.IndexOf('=', StringComparison.Ordinal);
                var open = line.IndexOf('\'', StringComparison.Ordinal);
                var close = line.LastIndexOf('\'');
                parameters.Add((line[3..eq], line[(open + 1)..close]));
            }
            else
            {
                query.AppendLine(line);
            }
        }

        var text = query.ToString();
        foreach (var (name, value) in parameters.OrderByDescending(parameter => parameter.Name.Length))
        {
            text = text.Replace(name, $"'{value.Replace("'", "''", StringComparison.Ordinal)}'", StringComparison.Ordinal);
        }

        return text;
    }

    private static async Task<List<(string DeliveryId, string Outcome, string? Hash)>> ReadLegacyDeliveries(DroverDbContext db)
    {
        var connection = db.Database.GetDbConnection();
        if (connection.State != System.Data.ConnectionState.Open)
        {
            await connection.OpenAsync();
        }

        await using var command = connection.CreateCommand();
        command.CommandText = "SELECT delivery_id, outcome, signed_body_hash FROM routine_deliveries";
        command.Transaction = db.Database.CurrentTransaction?.GetDbTransaction();
        await using var reader = await command.ExecuteReaderAsync();
        var rows = new List<(string DeliveryId, string Outcome, string? Hash)>();
        while (await reader.ReadAsync())
        {
            var storedHash = await reader.IsDBNullAsync(2) ? null : reader.GetString(2);
            rows.Add((reader.GetString(0), reader.GetString(1), storedHash));
        }

        return rows;
    }

    private static async Task<string> Explain(DroverDbContext db, string sql)
    {
        var connection = db.Database.GetDbConnection();
        if (connection.State != System.Data.ConnectionState.Open)
        {
            await connection.OpenAsync();
        }

        await using var command = connection.CreateCommand();
        command.CommandText = $"EXPLAIN {sql}";
        command.Transaction = db.Database.CurrentTransaction?.GetDbTransaction();
        await using var reader = await command.ExecuteReaderAsync();
        var plan = new System.Text.StringBuilder();
        while (await reader.ReadAsync())
        {
            plan.AppendLine(reader.GetString(0));
        }

        return plan.ToString();
    }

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
