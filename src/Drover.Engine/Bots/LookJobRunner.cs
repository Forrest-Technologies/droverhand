namespace Drover.Engine.Bots;

/// <summary>A look job handed to the worker: whose it is and which bot it is for.</summary>
public sealed record LookJobTicket(Guid SpaceId, Guid UserId, Guid BotId, Guid JobId);

/// <summary>
/// Runs look jobs apart from the request that started them, so the work goes on when the page is closed. The job's
/// state is its row; this only holds the work in flight in this process. A space runs one job at a time and each
/// space has its own turn, so one space making many looks never holds up another's.
/// </summary>
public sealed class LookJobRunner(IServiceScopeFactory scopes, ILogger<LookJobRunner> logger)
{
    #region Private Fields

    private readonly Channel<LookJobTicket> waiting = Channel.CreateUnbounded<LookJobTicket>();

    private readonly ConcurrentDictionary<Guid, CancellationTokenSource> held = new();

    private readonly ConcurrentDictionary<Guid, SemaphoreSlim> turns = new();

    private readonly ConcurrentDictionary<Guid, Task> running = new();

    #endregion

    #region Public Methods

    public void Enqueue(LookJobTicket ticket)
    {
        held[ticket.JobId] = new CancellationTokenSource();
        waiting.Writer.TryWrite(ticket);
    }

    /// <summary>True while this process still has the job waiting or working.</summary>
    public bool Holds(Guid jobId) => held.ContainsKey(jobId);

    /// <summary>Stops the job's work at its next step. A job this process does not hold is left alone.</summary>
    public void Cancel(Guid jobId)
    {
        if (held.TryRemove(jobId, out var stop))
        {
            stop.Cancel();
        }
    }

    /// <summary>Takes jobs for as long as the server is up, then waits for the ones in flight to stop.</summary>
    public async Task Run(CancellationToken stopping)
    {
        try
        {
            await foreach (var ticket in waiting.Reader.ReadAllAsync(stopping))
            {
                running[ticket.JobId] = Work(ticket, stopping);
            }
        }
        catch (OperationCanceledException) when (stopping.IsCancellationRequested)
        {
            logger.LogDebug("The look job queue is stopping with {Count} jobs in flight", running.Count);
        }

        await Task.WhenAll(running.Values);
    }

    #endregion

    #region Private Methods

    private async Task Work(LookJobTicket ticket, CancellationToken stopping)
    {
        await Task.Yield();
        if (!held.TryGetValue(ticket.JobId, out var stop))
        {
            running.TryRemove(ticket.JobId, out _);
            return;
        }

        using var both = CancellationTokenSource.CreateLinkedTokenSource(stopping, stop.Token);
        var turn = turns.GetOrAdd(ticket.SpaceId, _ => new SemaphoreSlim(1, 1));
        var entered = false;
        try
        {
            await turn.WaitAsync(both.Token);
            entered = true;
            await using var scope = scopes.CreateAsyncScope();
            scope.ServiceProvider.GetRequiredService<TenantContext>().Set(ticket.SpaceId, ticket.UserId);
            await scope.ServiceProvider.GetRequiredService<LookJobMaker>().Make(ticket, both.Token);
        }
        catch (OperationCanceledException)
        {
            logger.LogInformation("Look job {JobId} for bot {BotId} was stopped", ticket.JobId, ticket.BotId);

            // A job the server stopped under says so at once. One a person stopped is already gone.
            if (stopping.IsCancellationRequested)
            {
                await Fail(ticket, LookWords.Lost);
            }
        }
        catch (Exception failure)
        {
            logger.LogError(failure, "Look job {JobId} for bot {BotId} failed", ticket.JobId, ticket.BotId);
            await Fail(ticket, "DroverHand could not finish this look. Start it again.");
        }
        finally
        {
            if (entered)
            {
                turn.Release();
            }

            held.TryRemove(ticket.JobId, out _);
            running.TryRemove(ticket.JobId, out _);
        }
    }

    private async Task Fail(LookJobTicket ticket, string problem)
    {
        try
        {
            await using var scope = scopes.CreateAsyncScope();
            scope.ServiceProvider.GetRequiredService<TenantContext>().Set(ticket.SpaceId, ticket.UserId);
            await scope.ServiceProvider.GetRequiredService<LookJobMaker>().Fail(
                ticket.JobId,
                problem,
                CancellationToken.None);
        }
        catch (Exception failure)
        {
            logger.LogError(failure, "Look job {JobId} could not be marked as failed", ticket.JobId);
        }
    }

    #endregion
}
