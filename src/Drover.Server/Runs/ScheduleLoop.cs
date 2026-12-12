namespace Drover.Server.Runs;

/// <summary>
/// The scheduler: sends the schedules that have come due, once when the server starts and then every
/// <see cref="ScheduleRunner.Interval"/>, while the server is up. On an independent loop with the same interval,
/// it claims the people whose initiative checks have come due (<see cref="InitiativeRunner"/>), so a slow change feed
/// never holds scheduled messages back. Every server runs both loops; the claims in <c>sys.claim_due_schedules</c> and
/// <c>sys.claim_due_initiative</c> handle each row once however many there are. All of the work is in
/// <c>Drover.Engine</c>. A pass that fails is logged and the next one tries again. When this server's clock and the
/// database's are too far apart for the claim to accept, it says so in a warning, at most once every
/// <see cref="ClockWarningEvery"/>, since nothing is claimed and nothing else would say why.
/// </summary>
public sealed class ScheduleLoop(
    ScheduleRunner runner,
    InitiativeRunner initiative,
    TimeProvider time,
    ILogger<ScheduleLoop> logger) : BackgroundService
{
    #region Private Fields

    private DateTimeOffset? lastClockWarningAt;

    #endregion

    #region Properties

    /// <summary>The least time between two warnings that the clocks differ.</summary>
    public static TimeSpan ClockWarningEvery { get; } = TimeSpan.FromMinutes(10);

    #endregion

    #region Protected Methods

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        try
        {
            await RunPasses(SendOnce, CheckInitiativeOnce, time, stoppingToken);
        }
        catch (OperationCanceledException stopping) when (stoppingToken.IsCancellationRequested)
        {
            logger.LogDebug("The scheduler is stopping: {Reason}", stopping.GetType().Name);
        }
    }

    #endregion

    #region Pass Scheduling

    internal static Task RunPasses(
        Func<CancellationToken, Task> sendSchedules,
        Func<CancellationToken, Task> checkInitiative,
        TimeProvider time,
        CancellationToken stoppingToken) =>
        Task.WhenAll(
            RunPass(sendSchedules, time, stoppingToken),
            RunPass(checkInitiative, time, stoppingToken));

    private static async Task RunPass(
        Func<CancellationToken, Task> pass,
        TimeProvider time,
        CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(ScheduleRunner.Interval, time);

        do
        {
            await pass(stoppingToken);
        }
        while (await timer.WaitForNextTickAsync(stoppingToken));
    }

    #endregion

    #region Clock Warnings

    /// <summary>
    /// Logs a warning when the runner's last pass found the clocks too far apart for the claim, unless one was logged
    /// less than <see cref="ClockWarningEvery"/> ago.
    /// </summary>
    internal void WarnWhenClocksDiffer()
    {
        if (runner.ClockAhead is not { } ahead || ScheduleRunner.ClaimsWith(ahead))
        {
            return;
        }

        var now = time.GetUtcNow();

        if (lastClockWarningAt is { } last && now - last < ClockWarningEvery && now >= last)
        {
            return;
        }

        lastClockWarningAt = now;
        logger.LogWarning(
            "This server's clock is {Minutes} minutes {Direction} the database's, so due schedules are not claimed",
            ScheduleRunner.WholeMinutes(ahead),
            ahead > TimeSpan.Zero ? "ahead of" : "behind");
    }

    #endregion

    #region Private Methods

    private async Task SendOnce(CancellationToken stoppingToken)
    {
        try
        {
            var handled = await runner.SendDue(stoppingToken);

            if (handled > 0)
            {
                logger.LogInformation("Handled {Count} due schedules", handled);
            }

            WarnWhenClocksDiffer();
        }
        catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception failure)
        {
            logger.LogWarning("Looking for due schedules failed: {Failure}", failure.GetType().Name);
        }
    }

    private async Task CheckInitiativeOnce(CancellationToken stoppingToken)
    {
        try
        {
            var started = await initiative.RunDue(stoppingToken);

            if (started > 0)
            {
                logger.LogInformation("Started {Count} planning passes", started);
            }
        }
        catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception failure)
        {
            logger.LogWarning("Looking for due initiative checks failed: {Failure}", failure.GetType().Name);
        }
    }

    #endregion
}
