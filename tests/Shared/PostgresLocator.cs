namespace Drover.Tests.Common;

/// <summary>
/// Finds one PostgreSQL for a test assembly, and says in one sentence what went wrong when it cannot. Environment
/// and the container start are parameters so the two messages can be tested without Docker. A connection string
/// never appears in either message: only its parsed host, port and user do. A <see cref="PostgresAttempt"/> makes
/// every caller that shares it await one attempt; the assembly fixtures share one for the whole process. A timeout
/// while opening the connection is tried again briefly, because a loaded runner can answer the port check and still
/// be too slow for the first connection.
/// </summary>
public sealed class PostgresLocator(
    Func<string?> environment,
    Func<CancellationToken, Task<string>> startContainer,
    PostgresAttempt? attempt = null,
    Func<string, CancellationToken, Task>? openConnection = null)
{
    #region Private Fields

    private const int MaxAttempts = 3;

    private static readonly TimeSpan retryDelay = TimeSpan.FromMilliseconds(150);

    private readonly object gate = new();

    private Task<string>? ownAttempt;

    #endregion

    #region Properties

    /// <summary>The one attempt every assembly fixture in this process uses.</summary>
    public static PostgresAttempt SharedAttempt { get; } = new();

    #endregion

    #region Public Methods

    /// <summary>The locator the assembly fixtures use: the same attempt for the whole process.</summary>
    public static PostgresLocator Shared(Func<CancellationToken, Task<string>> start) =>
        new(() => Environment.GetEnvironmentVariable("DROVER_TEST_POSTGRES"), start, SharedAttempt);

    public Task<string> Find(CancellationToken cancellationToken) =>
        attempt is not null
            ? attempt.Get(() => FindNow(cancellationToken))
            : Own(() => FindNow(cancellationToken));

    #endregion

    #region Private Methods

    private Task<string> Own(Func<Task<string>> create)
    {
        lock (gate)
        {
            return ownAttempt ??= create();
        }
    }

    private async Task<string> FindNow(CancellationToken cancellationToken)
    {
        var named = environment();

        if (!string.IsNullOrWhiteSpace(named))
        {
            await CheckNamed(named, cancellationToken);
            return named;
        }

        try
        {
            return await startContainer(cancellationToken);
        }
        catch (Exception failed)
        {
            throw new TestEnvironmentException(
                $"""
                No PostgreSQL for the tests. DROVER_TEST_POSTGRES is not set, so a container of postgres:16-alpine was tried through Docker and did not start ({failed.GetType().Name}). Fix one of: start Docker and run again; or run `eval "$(scripts/dev-postgres.sh start)"` and run again.
                """,
                failed);
        }
    }

    private async Task CheckNamed(string named, CancellationToken cancellationToken)
    {
        NpgsqlConnectionStringBuilder parsed;

        try
        {
            parsed = new NpgsqlConnectionStringBuilder(named) { Timeout = 5 };
        }
        catch (Exception failed)
        {
            throw new TestEnvironmentException(
                $"DROVER_TEST_POSTGRES could not be read: {failed.GetType().Name}. Correct the variable.",
                failed);
        }

        var attemptNumber = 0;

        while (true)
        {
            try
            {
                cancellationToken.ThrowIfCancellationRequested();
                attemptNumber++;
                await OpenConnection(parsed.ConnectionString, cancellationToken);
                return;
            }
            catch (Exception failed)
            {
                if (attemptNumber == MaxAttempts || !IsTimeout(failed))
                {
                    throw NamedFailure(parsed, attemptNumber, failed);
                }

                try
                {
                    await Task.Delay(retryDelay, cancellationToken);
                }
                catch (OperationCanceledException cancelled)
                {
                    throw NamedFailure(parsed, attemptNumber, cancelled);
                }
            }
        }
    }

    private Task OpenConnection(string connectionString, CancellationToken cancellationToken)
    {
        if (openConnection is null)
        {
            return Open(connectionString, cancellationToken);
        }

        return openConnection(connectionString, cancellationToken);
    }

    private static async Task Open(string connectionString, CancellationToken cancellationToken)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync(cancellationToken);
    }

    private static TestEnvironmentException NamedFailure(
        NpgsqlConnectionStringBuilder parsed,
        int attemptNumber,
        Exception failed)
    {
        var attempts = attemptNumber == 1 ? "1 attempt" : $"{attemptNumber} attempts";
        return new TestEnvironmentException(
            $"""
            DROVER_TEST_POSTGRES names {parsed.Host}:{parsed.Port} as {parsed.Username}, and the connection check failed after {attempts}: {failed.GetType().Name}. Start it with `eval "$(scripts/dev-postgres.sh start)"` or correct the variable. The value is not shown here because it may hold a password.
            """,
            failed);
    }

    private static bool IsTimeout(Exception failed)
    {
        for (var cause = failed; cause is not null; cause = cause.InnerException)
        {
            if (cause is OperationCanceledException or PostgresException)
            {
                return false;
            }

            if (cause is TimeoutException)
            {
                return true;
            }
        }

        return failed is NpgsqlException
            && (failed.Message.Contains("timed out", StringComparison.OrdinalIgnoreCase)
                || failed.Message.Contains("timeout", StringComparison.OrdinalIgnoreCase));
    }

    #endregion
}
