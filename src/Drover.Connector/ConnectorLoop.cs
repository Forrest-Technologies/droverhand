namespace Drover.Connector;

/// <summary>
/// One paired computer's connection to one space: it sends its full state, then asks the server for jobs and does at
/// most <see cref="MaxJobs"/> at once. It holds no process-wide state, so a host may run one loop per space. It refuses,
/// on this computer, a routine's job or a shared conversation's job unless the person allowed that here. When it stops,
/// every agent program it started stops with it. It reports a screen and does screen jobs only when its host hands it
/// the computer's <see cref="ScreenJobs"/>; without one it reports none and refuses each in words. A phone hands it
/// the one folder its person offered as <see cref="IFolderTree"/>, which is reported beside the guard's folders and
/// takes the file jobs.
/// </summary>
public sealed class ConnectorLoop(
    ConnectorApi api,
    ConnectorSettings settings,
    FolderGuard guard,
    IConnectorTokenStore store,
    ILogger logger,
    TimeProvider? clock = null,
    Func<AgentCommand, string, AgentChannel>? startAgent = null,
    ScreenJobs? screen = null,
    IFolderTree? tree = null) : IDisposable
{
    #region Private Fields

    private readonly SemaphoreSlim slots = new(MaxJobs, MaxJobs);

    private readonly TimeProvider time = clock ?? TimeProvider.System;

    private readonly AcpAgents agents = new(
        settings.Agents, startAgent ?? LocalProcess.StartAgent, logger, clock,
        settings.AgentSessionsFile, settings.MaxAgents);

    /// <summary>Whose screen jobs these are, by the names the server gave at pairing. Read once, when the loop starts.</summary>
    private ScreenCaller? caller;

    /// <summary>How many claims in a row could not reach the server.</summary>
    private int failedClaims;

    #endregion

    #region Constants

    public const int MaxJobs = 8;

    public const string RoutinesOffSentence =
        "This computer does not let routines use it. Its person can allow that where the connector runs.";

    public const string SharedOffSentence =
        "This computer does not take work from shared conversations. Its person can allow that where the connector runs.";

    public static readonly TimeSpan HeartbeatEvery = TimeSpan.FromSeconds(15);

    public static readonly TimeSpan RetryAfter = TimeSpan.FromSeconds(5);

    #endregion

    #region Public Methods

    /// <summary>
    /// Runs until <paramref name="cancellationToken"/> ends it. Throws <see cref="ConnectorRemovedException"/>, after forgetting
    /// the token, when the server no longer knows this computer.
    /// </summary>
    public async Task Run(CancellationToken cancellationToken)
    {
        List<Task> running = [];

        try
        {
            await api.SendState(await State(cancellationToken), cancellationToken);

            while (!cancellationToken.IsCancellationRequested)
            {
                await slots.WaitAsync(cancellationToken);
                var job = await ClaimOrWait(cancellationToken);

                if (job is null)
                {
                    slots.Release();
                    continue;
                }

                running.RemoveAll(task => task.IsCompleted);
                running.Add(Task.Run(() => Handle(job, cancellationToken), CancellationToken.None));
            }
        }
        catch (ConnectorRemovedException)
        {
            await store.Delete(CancellationToken.None);
            throw;
        }
        catch (OperationCanceledException exception) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogInformation(exception, "The connector stopped.");
        }
        finally
        {
            await agents.DisposeAsync();
            await Task.WhenAll(running).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        }
    }

    public void Dispose() => slots.Dispose();

    #endregion

    #region Private Methods

    private async Task<ConnectorStateRequest> State(CancellationToken cancellationToken)
    {
        if (screen is null)
        {
            return new(OfferedFolders(), agents.Names, settings.Version, settings.AllowRoutines, settings.AllowShared);
        }

        var credential = await store.Load(cancellationToken) ?? throw new ConnectorRemovedException();
        caller = new ScreenCaller(credential.ConnectorId, credential.ConnectorName, credential.AccountName);
        return new(
            OfferedFolders(),
            agents.Names,
            settings.Version,
            settings.AllowRoutines,
            settings.AllowShared,
            await screen.Offered(cancellationToken));
    }

    private List<ConnectorFolderItem> OfferedFolders()
    {
        List<ConnectorFolderItem> folders = [.. guard.Folders];

        if (tree?.Offered is { } folder)
        {
            folders.Add(folder);
        }

        return folders;
    }

    /// <summary>
    /// The next job, or null. A claim waits at the server for a job, so a phone's network or a proxy may drop it
    /// while it waits: the first claim that fails is asked again at once, so a job queued meanwhile is not left
    /// waiting, and only a second failure in a row waits <see cref="RetryAfter"/>.
    /// </summary>
    private async Task<ConnectorJobAssignment?> ClaimOrWait(CancellationToken cancellationToken)
    {
        try
        {
            var job = await api.Claim(cancellationToken);
            failedClaims = 0;
            return job;
        }
        catch (HttpRequestException exception)
        {
            logger.LogWarning(exception, "The server could not be reached. Trying again.");

            if (++failedClaims > 1)
            {
                await Task.Delay(RetryAfter, time, cancellationToken);
            }

            return null;
        }
    }

    private async Task Handle(ConnectorJobAssignment job, CancellationToken stopping)
    {
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(stopping);

        try
        {
            logger.LogInformation("{Job}", Describe(job));
            var refusal = Refusal(job);

            if (refusal is not null)
            {
                logger.LogInformation("  refused: {Refusal}", refusal);
                await api.Result(job, new LocalJobOutcome(JsonSerializer.SerializeToElement(new LocalJobError(refusal)), true), stopping);
                return;
            }

            var beating = Beat(job, cancel);
            var outcome = await new LocalJobs(guard, agents, screen, caller, tree).Do(
                job.Kind,
                job.Request,
                async (stream, text) =>
                {
                    if (!await api.Output(job, stream, text, cancel.Token))
                    {
                        await cancel.CancelAsync();
                    }
                },
                cancel.Token);
            await cancel.CancelAsync();
            await beating.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
            await api.Result(job, outcome, stopping);
        }
        catch (OperationCanceledException exception) when (cancel.IsCancellationRequested)
        {
            logger.LogInformation(exception, "  stopped");
        }
        catch (HttpRequestException exception)
        {
            logger.LogWarning(exception, "  the server could not be reached");
        }
        catch (ConnectorRemovedException exception)
        {
            logger.LogWarning(exception, "  {Sentence}", ConnectorRemovedException.Sentence);
        }
        finally
        {
            slots.Release();
        }
    }

    /// <summary>Why this computer refuses the job whatever the server allowed, or null.</summary>
    private string? Refusal(ConnectorJobAssignment job) =>
        job.Unattended && ScreenJobs.IsScreenJob(job.Kind) ? ScreenJobs.RoutineSentence
        : job.Unattended && !settings.AllowRoutines ? RoutinesOffSentence
        : job.Shared && !settings.AllowShared ? SharedOffSentence
        : null;

    /// <summary>Keeps the job's lease until <paramref name="cancel"/> ends, and cancels the job when the server says so.</summary>
    private async Task Beat(ConnectorJobAssignment job, CancellationTokenSource cancel)
    {
        while (!cancel.IsCancellationRequested)
        {
            await Task.Delay(HeartbeatEvery, time, cancel.Token);

            if (!await api.Heartbeat(job, cancel.Token))
            {
                await cancel.CancelAsync();
            }
        }
    }

    private static string Describe(ConnectorJobAssignment job)
    {
        var what = job.Kind switch
        {
            ConnectorJobKinds.Run => job.Request.TryGetProperty("command", out var command) ? command.GetString() : null,
            ConnectorJobKinds.Agent => job.Request.TryGetProperty("agent", out var agent) && agent.ValueKind is JsonValueKind.String ? agent.GetString() : "the first agent",
            _ => job.Request.TryGetProperty("path", out var path) ? path.GetString() : null,
        };
        var line = what is null ? job.Kind : $"{job.Kind}: {what.ReplaceLineEndings(" ")}";
        return line.Length > 120 ? $"{line[..117]}..." : line;
    }

    #endregion
}
