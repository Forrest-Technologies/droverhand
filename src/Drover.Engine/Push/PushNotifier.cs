namespace Drover.Engine.Push;

/// <summary>
/// Wakes a person's devices when a run of theirs finishes, fails, or waits on them, and they have no live view of the
/// space open. The decision to wake is taken when the run ends; the sending happens off the run's path. Each tenant
/// transaction here is short: one to read the person's devices and choice, none while a push service is asked, one to
/// forget the devices the push service says are gone. A push the service could not take is tried again later.
/// </summary>
public sealed class PushNotifier(
    IEnumerable<IPushChannel> channels,
    IEnumerable<IExpoPushChannel> expoChannels,
    UserSignalHub signals,
    RunScopes scopes,
    IOptions<RunOptions> options,
    IOptions<DeploymentPolicyOptions> policy,
    TimeProvider time,
    ILogger<PushNotifier> logger) : IDisposable
{
    #region Private Fields

    private readonly IPushChannel? channel = channels.FirstOrDefault();

    private readonly IExpoPushChannel? expo = expoChannels.FirstOrDefault();

    private readonly CancellationTokenSource stopping = new();

    #endregion

    #region Public Methods

    /// <summary>The wake-up a root run's end calls for, or null when it calls for none (a cancelled run, a running one).</summary>
    public static string? KindFor(RunStatus status) => status switch
    {
        RunStatus.Completed => PushKinds.RunFinished,
        RunStatus.Failed => PushKinds.RunFailed,
        RunStatus.Waiting => PushKinds.ApprovalWaiting,
        _ => null,
    };

    /// <summary>
    /// Wakes the person's devices about a root run that ended as <paramref name="status"/>, unless the person is
    /// watching the space right now. Returns at once; the push is sent in the background.
    /// </summary>
    public void RunEnded(Guid spaceId, Guid userId, Guid botId, Guid threadId, RunStatus status)
    {
        if (!CanWake || KindFor(status) is not { } kind || signals.IsWatched(spaceId, userId))
        {
            return;
        }

        var job = new PushJob(spaceId, userId, botId, new PushWakeUp(kind, threadId), null, 0);

        // A run can end inside its own tenant transaction. The push must not inherit it, so the context does not flow.
        using (ExecutionContext.SuppressFlow())
        {
            _ = Task.Run(() => Send(job));
        }
    }

    /// <summary>
    /// Wakes the person's devices about a message a bot posted to them on its own, unless they are watching the space
    /// right now. The bot's push mute holds it back like any other push. Returns at once; the push is sent in the background.
    /// </summary>
    public void Outreach(Guid spaceId, Guid userId, Guid botId, Guid threadId)
    {
        if (!CanWake || signals.IsWatched(spaceId, userId))
        {
            return;
        }

        var job = new PushJob(spaceId, userId, botId, new PushWakeUp(PushKinds.Outreach, threadId), null, 0);

        // The post can end inside its own tenant transaction. The push must not inherit it, so the context does not flow.
        using (ExecutionContext.SuppressFlow())
        {
            _ = Task.Run(() => Send(job));
        }
    }

    /// <summary>
    /// One try at a job: each device the job is for is asked once. Returns the job for the devices whose push service
    /// asked to be tried again, or null when there is nothing more to do.
    /// </summary>
    public async Task<PushJob?> Deliver(PushJob job, CancellationToken cancellationToken)
    {
        if (!CanWake)
        {
            return null;
        }

        var tenant = scopes.For(job.SpaceId, job.UserId);
        var wakeUp = await tenant.Transact(
            services => WakeUpFor(services, job, cancellationToken),
            cancellationToken);
        if (wakeUp is null)
        {
            return null;
        }

        job = job with { WakeUp = wakeUp };
        List<Guid> later = [];
        if (channel is not null)
        {
            later.AddRange(await DeliverWeb(tenant, channel, job, cancellationToken));
        }

        List<Guid> expoLater = [];
        if (ExpoOn)
        {
            expoLater.AddRange(await DeliverExpo(tenant, job, cancellationToken));
        }

        var retry = later.Count > 0 || expoLater.Count > 0;
        return retry && job.Attempt < options.Value.PushRetryDelays.Count
            ? job with
            {
                DeviceIds = later.Count > 0 ? later : job.DeviceIds,
                ExpoIds = expoLater.Count > 0 ? expoLater : job.ExpoIds,
                Attempt = job.Attempt + 1,
            }
            : null;
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        stopping.Cancel();
        stopping.Dispose();
    }

    #endregion

    #region Private Methods

    private bool CanWake => channel is not null || ExpoOn;

    private bool ExpoOn => expo is not null && policy.Value.Rules.AllowExpoPush;

    private async Task<IReadOnlyList<Guid>> DeliverWeb(
        RunTenant tenant,
        IPushChannel to,
        PushJob job,
        CancellationToken cancellationToken)
    {
        var devices = await tenant.Transact(services => DevicesFor(services, job, cancellationToken), cancellationToken);
        List<Guid> gone = [];
        List<Guid> later = [];

        foreach (var device in devices)
        {
            var outcome = await SendTo(to, device, job.WakeUp, cancellationToken);
            (outcome switch
            {
                PushOutcome.SubscriptionGone => gone,
                PushOutcome.RetryLater => later,
                _ => null,
            })?.Add(device.Id);
        }

        if (gone.Count > 0)
        {
            await tenant.Transact(
                services => services.GetRequiredService<PushRepository>().RemoveSubscriptions(gone, cancellationToken),
                cancellationToken);
            logger.LogInformation("Forgot {Count} devices their push service reports gone", gone.Count);
        }

        return later;
    }

    private async Task<IReadOnlyList<Guid>> DeliverExpo(RunTenant tenant, PushJob job, CancellationToken cancellationToken)
    {
        var registrations = await tenant.Transact(services => ExpoFor(services, job, cancellationToken), cancellationToken);
        List<Guid> gone = [];
        List<Guid> later = [];
        var now = time.GetUtcNow();

        foreach (var registration in registrations)
        {
            var result = await SendExpo(registration, cancellationToken);
            if (result.Outcome is PushOutcome.SubscriptionGone)
            {
                gone.Add(registration.Id);
            }
            else if (result.Outcome is PushOutcome.RetryLater)
            {
                later.Add(registration.Id);
            }
            else if (result.TicketId is { } ticket)
            {
                await tenant.Transact(
                    services => services.GetRequiredService<ExpoPushRepository>()
                        .RememberTicket(registration.Id, ticket, now, cancellationToken),
                    cancellationToken);
            }
        }

        if (gone.Count > 0)
        {
            await tenant.Transact(
                services => services.GetRequiredService<ExpoPushRepository>().RemoveIds(gone, cancellationToken),
                cancellationToken);
            logger.LogInformation("Forgot {Count} Expo installations the push service reports gone", gone.Count);
        }

        return later;
    }

    private async Task<ExpoPushSendResult> SendExpo(ExpoPushRegistration registration, CancellationToken cancellationToken)
    {
        try
        {
            return await expo!.Send(registration.Token, cancellationToken);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger.LogError(exception, "An Expo push to installation {RegistrationId} failed; it will be tried again", registration.Id);
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }
    }

    /// <summary>One device's try. A failure of one device is that device's alone: the others are still sent to.</summary>
    private async Task<PushOutcome> SendTo(IPushChannel to, PushSubscription device, PushWakeUp wakeUp, CancellationToken cancellationToken)
    {
        try
        {
            return await to.Send(device, wakeUp, cancellationToken);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger.LogError(exception, "A push to device {SubscriptionId} failed; it will be tried again", device.Id);
            return PushOutcome.RetryLater;
        }
    }

    /// <summary>Tries the job, and again after each delay while a push service asks for it, until the server stops.</summary>
    private async Task Send(PushJob job)
    {
        try
        {
            // Read inside the try: a notifier disposed while the server stops has no token to give.
            var token = stopping.Token;
            var next = await Deliver(job, token);

            while (next is not null)
            {
                await Task.Delay(options.Value.PushRetryDelays[next.Attempt - 1], time, token);
                next = await Deliver(next, token);
            }
        }
        catch (Exception exception) when (exception is OperationCanceledException or ObjectDisposedException)
        {
            logger.LogDebug(exception, "A push for thread {ThreadId} was not sent: the server is stopping", job.WakeUp.ThreadId);
        }
        catch (Exception exception)
        {
            logger.LogError(exception, "A push for thread {ThreadId} could not be sent", job.WakeUp.ThreadId);
        }
    }

    /// <summary>The person's devices this job is for, or none when the person has asked the bot not to notify them.</summary>
    private static async Task<IReadOnlyList<PushSubscription>> DevicesFor(IServiceProvider services, PushJob job, CancellationToken cancellationToken)
    {
        var push = services.GetRequiredService<PushRepository>();

        if (await push.IsMuted(job.BotId, job.UserId, cancellationToken))
        {
            return [];
        }

        var devices = await push.ListSubscriptions(cancellationToken);
        return job.DeviceIds is { } only ? [.. devices.Where(device => only.Contains(device.Id))] : devices;
    }

    private static async Task<IReadOnlyList<ExpoPushRegistration>> ExpoFor(
        IServiceProvider services,
        PushJob job,
        CancellationToken cancellationToken)
    {
        var push = services.GetRequiredService<PushRepository>();
        if (await push.IsMuted(job.BotId, job.UserId, cancellationToken))
        {
            return [];
        }

        var registrations = await services.GetRequiredService<ExpoPushRepository>().List(cancellationToken);
        return job.ExpoIds is { } only ? [.. registrations.Where(row => only.Contains(row.Id))] : registrations;
    }

    private static async Task<PushWakeUp?> WakeUpFor(
        IServiceProvider services,
        PushJob job,
        CancellationToken cancellationToken)
    {
        if (job.WakeUp.Kind is not PushKinds.ApprovalWaiting)
        {
            return job.WakeUp;
        }

        var pending = await services.GetRequiredService<ToolCallRepository>()
            .ListPendingApprovals(job.WakeUp.ThreadId, cancellationToken);
        if (pending.Count == 0)
        {
            return null;
        }

        return pending.Any(call => ComputerTools.IsAskSecret(call.ToolName))
            ? job.WakeUp with { Kind = PushKinds.SecretInputWaiting }
            : job.WakeUp;
    }

    #endregion
}


/// <summary>
/// One wake-up for one person's devices. <see cref="DeviceIds"/> is null on the first try, which is for every device
/// of theirs, and names the devices still owed it on a later try.
/// </summary>
public sealed record PushJob(
    Guid SpaceId,
    Guid UserId,
    Guid BotId,
    PushWakeUp WakeUp,
    IReadOnlyList<Guid>? DeviceIds,
    int Attempt,
    IReadOnlyList<Guid>? ExpoIds = null);
