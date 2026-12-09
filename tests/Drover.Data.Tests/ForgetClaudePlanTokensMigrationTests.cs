namespace Drover.Data.Tests;

/// <summary>
/// Before the Claude runner, a Claude plan sign-in kept the provider's own tokens in the vault. The migration removes
/// every such sign-in with its secret, in every space, and leaves a sign-in to any other kind of connection alone.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class ForgetClaudePlanTokensMigrationTests(PostgresFixture postgres)
{
    #region Private Fields

    private const string Before = "20261208150000_SandboxPauseExpired";

    private const string Migration = "20261208170000_ForgetClaudePlanTokens";

    #endregion

    #region Tests

    [Fact]
    public async Task A_Claude_plan_sign_in_goes_with_its_secret_in_every_space_and_another_kind_stays()
    {
        await using var scratch = await postgres.CreateScratchDatabase();
        await using var provider = scratch.BuildServices();
        var world = await TenantWorld.Seed(provider);
        var claudeA = await SaveSignIn(provider, world.SpaceA, world.UserA1, "anthropic_signin");
        var claudeB = await SaveSignIn(provider, world.SpaceB, world.UserB1, "anthropic_signin");
        var otherA = await SaveSignIn(provider, world.SpaceA, world.UserA1, "openai_signin");
        await MigrateTo(scratch, Before);
        await MigrateTo(scratch, Migration);

        (await Forced(scratch)).Should().BeEquivalentTo(
            ["model_connections", "model_connection_credentials", "secrets"],
            "the migration turns row-level security back on for every table it touched");

        foreach (var gone in new[] { claudeA, claudeB })
        {
            (await Count(scratch, "model_connection_credentials", gone.CredentialId)).Should().Be(0);
            (await Count(scratch, "secrets", gone.SecretId)).Should().Be(0, "the old tokens must not stay on the server");
        }

        (await Count(scratch, "model_connection_credentials", otherA.CredentialId)).Should().Be(1);
        (await Count(scratch, "secrets", otherA.SecretId)).Should().Be(1);
    }

    #endregion

    #region Private Methods

    /// <summary>A model connection of <paramref name="kind"/> with one person's sign-in and its secret, saved as that person.</summary>
    private static async Task<(Guid CredentialId, Guid SecretId)> SaveSignIn(IServiceProvider provider, Guid spaceId, Guid userId, string kind)
    {
        await using var session = await TenantSession.Open(provider, spaceId, userId);
        var connection = CoreRows.NewConnection();
        connection.Kind = kind;
        var secret = new Secret { AudienceUserId = userId, Kind = SecretKind.OauthTokens, Ciphertext = [0], CreatedByUserId = userId, CreatedAt = DateTimeOffset.UtcNow };
        var credential = new ModelConnectionCredential { ModelConnectionId = connection.Id, AudienceUserId = userId, SecretId = secret.Id };
        session.Db.ModelConnections.Add(connection);
        session.Db.Secrets.Add(secret);
        session.Db.ModelConnectionCredentials.Add(credential);
        await session.Commit();
        return (credential.Id, secret.Id);
    }

    private static async Task<long> Count(ScratchDatabase scratch, string table, Guid id)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(TestContext.Current.CancellationToken);
        await Execute(connection, transaction, $"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY");
        await using var command = new NpgsqlCommand($"SELECT count(*) FROM {table} WHERE id = @id", connection, transaction);
        command.Parameters.AddWithValue("id", id);
        var count = (long)(await command.ExecuteScalarAsync(TestContext.Current.CancellationToken))!;
        // Rolled back, so reading never changes the tables' settings.
        await transaction.RollbackAsync(TestContext.Current.CancellationToken);
        return count;
    }

    /// <summary>Which of the tables the migration touched force row-level security on their owner.</summary>
    private static async Task<List<string>> Forced(ScratchDatabase scratch)
    {
        await using var connection = new NpgsqlConnection(scratch.OwnerConnectionString);
        await connection.OpenAsync(TestContext.Current.CancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relforcerowsecurity AND relname IN ('model_connections', 'model_connection_credentials', 'secrets')",
            connection);
        await using var reader = await command.ExecuteReaderAsync(TestContext.Current.CancellationToken);
        List<string> names = [];

        while (await reader.ReadAsync(TestContext.Current.CancellationToken))
        {
            names.Add(reader.GetString(0));
        }

        return names;
    }

    private static async Task Execute(NpgsqlConnection connection, NpgsqlTransaction transaction, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection, transaction);
        await command.ExecuteNonQueryAsync(TestContext.Current.CancellationToken);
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
