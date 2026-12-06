namespace Drover.Data.Repositories;

/// <summary>A command could not be admitted to a sandbox because too many are already holding or waiting for it.</summary>
public sealed class SandboxBusyException(string message) : Exception(message);

/// <summary>How many commands may hold, or wait for, a sandbox's command lock at once.</summary>
public sealed record SandboxCommandLimits
{
    #region Properties

    /// <summary>Command locks held at once, in the whole server process. Each holds one database session.</summary>
    public int MaxHeld { get; init; } = 24;

    /// <summary>Command locks one space holds at once, so one space cannot take every session.</summary>
    public int MaxHeldPerSpace { get; init; } = 8;

    /// <summary>The holder and the waiters of one sandbox: a model may call several tools at once. A waiter holds no database session.</summary>
    public int MaxQueuedPerSandbox { get; init; } = 16;

    /// <summary>
    /// How long a waiter queues behind the holder of its sandbox in this process before it is refused, and again how
    /// long it waits for the database lock another server process may hold.
    /// </summary>
    public TimeSpan WaitForTurn { get; init; } = TimeSpan.FromSeconds(30);

    #endregion
}

/// <summary>
/// The locks that keep one sandbox from being changed under a command and the network rules from being changed under
/// a sandbox at once, and keep either from costing the server its database sessions: waiters queue in the process and
/// hold no session, and the sessions that are held are few, whatever a caller asks for. The command lock and the
/// network lock are different locks on the same bounds: a network change never waits behind a command on the same
/// sandbox. No tenant transaction stays open while either is waited on or held.
/// </summary>
public sealed class SandboxCommandLocks(
    string connectionString,
    ILogger<SandboxCommandLocks> logger,
    SandboxCommandLimits? limits = null)
{
    #region Private Fields

    // A different key from the copy fence (0x07): one sandbox's command admission, held on its own connection
    // until the provider call returns. The network lock is the next key, so the two never wait on each other.
    private const long CommandLockSeed = 0x44524F56_45520008;

    private const long NetworkLockSeed = 0x44524F56_45520009;

    private readonly SandboxCommandLimits bounds = limits ?? new();

    private readonly object sync = new();

    private readonly Dictionary<Guid, SandboxTurn> turns = [];

    private readonly Dictionary<Guid, SandboxTurn> networkTurns = [];

    private readonly Dictionary<Guid, int> heldPerSpace = [];

    private int held;

    #endregion

    #region Public Methods

    /// <summary>
    /// Takes the sandbox's command lock. The caller disposes the gate when the provider call is over. Throws
    /// <see cref="SandboxBusyException"/> when the bounds are reached, before any database session is opened.
    /// </summary>
    public Task<SandboxCommandGate> Hold(Guid spaceId, Guid sandboxId, CancellationToken cancellationToken) =>
        HoldWith(turns, CommandLockSeed, "command", spaceId, sandboxId, idleOnly: false, cancellationToken);

    /// <summary>
    /// Takes the sandbox's command lock only when nothing holds it or waits for it, in this process or another, and
    /// without waiting. Null when the sandbox is in use, or the bounds are reached: a caller that asks only to tidy up
    /// after itself leaves the sandbox alone then.
    /// </summary>
    public async Task<SandboxCommandGate?> HoldIfIdle(Guid spaceId, Guid sandboxId, CancellationToken cancellationToken)
    {
        try
        {
            return await HoldWith(turns, CommandLockSeed, "command", spaceId, sandboxId, idleOnly: true, cancellationToken);
        }
        catch (SandboxBusyException busy)
        {
            logger.LogDebug("Sandbox {SandboxId} is in use, so its command lock was not taken: {Message}", sandboxId, busy.Message);
            return null;
        }
    }

    /// <summary>
    /// Whether a command or write in this process waits for the sandbox's command lock while the caller holds it.
    /// </summary>
    public bool OthersWaitFor(Guid sandboxId)
    {
        lock (sync)
        {
            return turns.TryGetValue(sandboxId, out var turn) && turn.Queued > 1;
        }
    }

    /// <summary>
    /// Takes the sandbox's network lock, the lock a change to its network rules is applied under. It never waits
    /// behind a command on the same sandbox, and the sessions it takes count toward the same bounds as the command
    /// lock. The caller disposes the gate when the provider call is over. Throws <see cref="SandboxBusyException"/>
    /// when the bounds are reached, before any database session is opened.
    /// </summary>
    public Task<SandboxCommandGate> HoldNetwork(Guid spaceId, Guid sandboxId, CancellationToken cancellationToken) =>
        HoldWith(networkTurns, NetworkLockSeed, "network change", spaceId, sandboxId, idleOnly: false, cancellationToken);

    #endregion

    #region Private Methods

    private async Task<SandboxCommandGate> HoldWith(
        Dictionary<Guid, SandboxTurn> queue,
        long seed,
        string what,
        Guid spaceId,
        Guid sandboxId,
        bool idleOnly,
        CancellationToken cancellationToken)
    {
        var wait = idleOnly ? TimeSpan.Zero : bounds.WaitForTurn;
        var turn = await TakeTurn(queue, sandboxId, what, idleOnly, wait, cancellationToken);

        try
        {
            ReserveSession(spaceId, what);
        }
        catch
        {
            // The turn's semaphore is held and the room was never reserved: give back the turn only.
            turn.Semaphore.Release();
            EndTurn(queue, sandboxId, turn);
            throw;
        }

        // From here the gate owns the turn and the reserved room. It gives both back exactly once when it is
        // disposed, and a gate that fails to open disposes itself, so nothing below releases them again.
        var release = Once(() => Release(spaceId, sandboxId, turn, queue));
        return await OpenGate(sandboxId, seed, what, wait, release, cancellationToken);
    }

    private async Task<SandboxTurn> TakeTurn(
        Dictionary<Guid, SandboxTurn> queue,
        Guid sandboxId,
        string what,
        bool idleOnly,
        TimeSpan wait,
        CancellationToken cancellationToken)
    {
        SandboxTurn turn;
        lock (sync)
        {
            turn = queue.TryGetValue(sandboxId, out var existing) ? existing : queue[sandboxId] = new();
            if (idleOnly && turn.Queued > 0)
            {
                // In use here: an expected answer for a caller that only tidies up, so it is not logged.
                throw new SandboxBusyException($"This sandbox is busy with another {what}.");
            }

            if (turn.Queued >= bounds.MaxQueuedPerSandbox)
            {
                throw Busy($"Too many {what}s are waiting for this sandbox. Try again in a moment.");
            }

            turn.Queued++;
        }

        try
        {
            if (!await turn.Semaphore.WaitAsync(wait, cancellationToken))
            {
                throw Busy($"This sandbox is still busy with another {what}. Try again in a moment.");
            }
        }
        catch
        {
            EndTurn(queue, sandboxId, turn);
            throw;
        }

        return turn;
    }

    private void ReserveSession(Guid spaceId, string what)
    {
        lock (sync)
        {
            var space = heldPerSpace.GetValueOrDefault(spaceId);
            if (held >= bounds.MaxHeld || space >= bounds.MaxHeldPerSpace)
            {
                throw Busy($"The server is running as many sandbox {what}s as it allows. Try again in a moment.");
            }

            held++;
            heldPerSpace[spaceId] = space + 1;
        }
    }

    private static Action Once(Action action)
    {
        var done = 0;
        return () =>
        {
            if (Interlocked.Exchange(ref done, 1) == 0)
            {
                action();
            }
        };
    }

    private async Task<SandboxCommandGate> OpenGate(
        Guid sandboxId,
        long seed,
        string what,
        TimeSpan wait,
        Action release,
        CancellationToken cancellationToken)
    {
        var unpooled = new NpgsqlConnectionStringBuilder(connectionString) { Pooling = false }.ConnectionString;
        var connection = new NpgsqlConnection(unpooled);
        var gate = new SandboxCommandGate(connection, sandboxId, seed, what, wait, release, logger);

        try
        {
            await connection.OpenAsync(cancellationToken);
            await gate.Lock(cancellationToken);
            return gate;
        }
        catch
        {
            await gate.DisposeAsync();
            throw;
        }
    }

    private void Release(Guid spaceId, Guid sandboxId, SandboxTurn turn, Dictionary<Guid, SandboxTurn> queue)
    {
        lock (sync)
        {
            held--;
            if (heldPerSpace[spaceId] <= 1)
            {
                heldPerSpace.Remove(spaceId);
            }
            else
            {
                heldPerSpace[spaceId]--;
            }
        }

        turn.Semaphore.Release();
        EndTurn(queue, sandboxId, turn);
    }

    private void EndTurn(Dictionary<Guid, SandboxTurn> queue, Guid sandboxId, SandboxTurn turn)
    {
        lock (sync)
        {
            if (--turn.Queued == 0)
            {
                queue.Remove(sandboxId);
            }
        }
    }

    private SandboxBusyException Busy(string message)
    {
        logger.LogWarning("A sandbox lock was refused because the bounds are reached: {Message}", message);
        return new(message);
    }

    #endregion

    #region Nested Types

    private sealed class SandboxTurn
    {
        public SemaphoreSlim Semaphore { get; } = new(1, 1);

        public int Queued { get; set; }
    }

    #endregion
}
