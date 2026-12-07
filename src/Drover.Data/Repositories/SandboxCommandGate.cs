namespace Drover.Data.Repositories;

/// <summary>
/// The session lock that keeps one caller from changing a sandbox while another uses it: a command, or the network
/// rules. The caller holds it until the provider call returns, then releases it. No tenant transaction stays open
/// across that call. <see cref="SandboxCommandLocks"/> makes it.
/// </summary>
public sealed class SandboxCommandGate : IAsyncDisposable
{
    #region Private Fields

    private readonly NpgsqlConnection connection;

    private readonly Guid sandboxId;

    private readonly long seed;

    private readonly string what;

    private readonly TimeSpan waitForLock;

    private readonly Action release;

    private readonly ILogger logger;

    private bool held;

    private bool disposed;

    #endregion

    #region Constructors

    internal SandboxCommandGate(
        NpgsqlConnection connection,
        Guid sandboxId,
        long seed,
        string what,
        TimeSpan waitForLock,
        Action release,
        ILogger logger)
    {
        this.connection = connection;
        this.sandboxId = sandboxId;
        this.seed = seed;
        this.what = what;
        this.waitForLock = waitForLock;
        this.release = release;
        this.logger = logger;
    }

    #endregion

    #region Public Methods

    /// <summary>
    /// Releases the lock and the room it took, and closes the connection. A lock that cannot be released, because the
    /// connection dropped while the provider call ran, is released by closing the connection, so that is not an error
    /// for a command that already ran.
    /// </summary>
    public async ValueTask DisposeAsync()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;

        try
        {
            if (held)
            {
                held = false;
                await Unlock();
            }
        }
        finally
        {
            await connection.DisposeAsync();
            release();
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// Takes the advisory lock, waiting no longer than the wait the gate was given. The bound is the session's
    /// <c>lock_timeout</c>, so a lock held by another server process ends the wait on the database side, with no
    /// poll loop and nothing left waiting after the refusal. The refusal is the same busy sentence a caller gets
    /// from a full queue in this process, and the caller disposes the gate, which closes the session.
    /// </summary>
    internal async Task Lock(CancellationToken cancellationToken)
    {
        await BoundTheWait(cancellationToken);

        try
        {
            await Execute("SELECT pg_advisory_lock(hashtextextended(@sandbox, @seed))", cancellationToken);
        }
        catch (PostgresException failure) when (failure.SqlState == PostgresErrorCodes.LockNotAvailable)
        {
            logger.LogWarning(
                "A sandbox {What} lock was refused because another server process held it for {WaitMilliseconds} ms",
                what,
                (long)waitForLock.TotalMilliseconds);
            throw new SandboxBusyException($"This sandbox is still busy with another {what}. Try again in a moment.");
        }

        held = true;
    }

    private async Task BoundTheWait(CancellationToken cancellationToken)
    {
        // A lock_timeout of zero turns the bound off, so the shortest bound is one millisecond.
        var milliseconds = Math.Max(1L, (long)waitForLock.TotalMilliseconds);
        await using var command = new NpgsqlCommand("SELECT set_config('lock_timeout', @timeout, false)", connection);
        command.Parameters.AddWithValue("timeout", $"{milliseconds}ms");
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    private async Task Unlock()
    {
        try
        {
            await Execute("SELECT pg_advisory_unlock(hashtextextended(@sandbox, @seed))", CancellationToken.None);
        }
        catch (Exception failure) when (failure is NpgsqlException or InvalidOperationException or IOException)
        {
            logger.LogWarning(
                failure,
                "A sandbox command lock could not be released; closing its connection releases it");
        }
    }

    private async Task Execute(string sql, CancellationToken cancellationToken)
    {
        await using var command = new NpgsqlCommand(sql, connection);
        command.Parameters.AddWithValue("sandbox", sandboxId.ToString());
        command.Parameters.AddWithValue("seed", seed);
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    #endregion
}
