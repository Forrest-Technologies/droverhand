namespace Drover.Data.Repositories;

/// <summary>
/// A live secret submission holds a session lock from before its claim through its final write. Recovery takes the
/// same key without waiting. No tenant transaction stays open during typing, and closing the process releases it.
/// </summary>
public sealed class SecretInputLocks(string connectionString, ILogger<SecretInputLocks> logger) : IAsyncDisposable
{
    #region Private Fields

    private readonly Lock sync = new();

    private readonly HashSet<Held> held = [];

    private bool disposed;

    #endregion

    #region Constants

    internal const long SubmitLockSeed = 0x44524F56_4552000D;

    #endregion

    #region Public Methods

    /// <summary>Returns null when another submission or recovery holds this run. Nothing has been typed yet.</summary>
    public async Task<IAsyncDisposable?> TryHold(Guid runId, CancellationToken cancellationToken)
    {
        var connection = new NpgsqlConnection(
            new NpgsqlConnectionStringBuilder(connectionString) { Pooling = false }.ConnectionString);
        var holding = new Held(this, connection);
        try
        {
            lock (sync)
            {
                ObjectDisposedException.ThrowIf(disposed, this);
                held.Add(holding);
            }

            await connection.OpenAsync(cancellationToken);
            await using var command = new NpgsqlCommand(
                "SELECT pg_try_advisory_lock(hashtextextended(@run, @seed))", connection);
            command.Parameters.AddWithValue("run", runId.ToString());
            command.Parameters.AddWithValue("seed", SubmitLockSeed);
            if (await command.ExecuteScalarAsync(cancellationToken) is true)
            {
                return holding;
            }

            await holding.DisposeAsync();
            return null;
        }
        catch
        {
            await holding.DisposeAsync();
            throw;
        }
    }

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync()
    {
        Held[] closing;
        lock (sync)
        {
            disposed = true;
            closing = [.. held];
        }

        foreach (var holding in closing)
        {
            await holding.DisposeAsync();
        }
    }

    #endregion

    #region Private Methods

    private void Released(Held holding)
    {
        lock (sync)
        {
            held.Remove(holding);
        }

        logger.LogDebug("A secret submission lock was released");
    }

    #endregion

    #region Nested Types

    private sealed class Held(SecretInputLocks owner, NpgsqlConnection connection) : IAsyncDisposable
    {
        #region Private Fields

        private int disposed;

        #endregion

        #region Interface Implementations

        public async ValueTask DisposeAsync()
        {
            if (Interlocked.Exchange(ref disposed, 1) != 0)
            {
                return;
            }

            try
            {
                // This connection is unpooled: closing it releases every session lock even after a failed command.
                await connection.DisposeAsync();
            }
            finally
            {
                owner.Released(this);
            }
        }

        #endregion
    }

    #endregion
}
