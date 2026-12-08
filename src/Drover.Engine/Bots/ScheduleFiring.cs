namespace Drover.Engine.Bots;

/// <summary>What one due schedule came to: what happened, the conversation it went to, and the run it queued.</summary>
public sealed record ScheduleFire(ScheduleOutcome Outcome, Guid? ThreadId, QueuedRun? Queued);

/// <summary>The bounded raw body read before opening a tenant scope.</summary>
public sealed record CallBody(ReadOnlyMemory<byte> Raw, long Bytes, bool TooLarge)
{
    #region Constructors

    public CallBody(string text, long bytes, bool tooLarge) : this(Encoding.UTF8.GetBytes(text), bytes, tooLarge)
    {
    }

    #endregion

    #region Properties

    public string Text => Encoding.UTF8.GetString(Raw.Span);

    #endregion
}

/// <summary>
/// What running a schedule once now came to: the conversation it went to and the run that answers it, or why it was
/// not sent. With neither a conversation nor a problem, there is no such schedule.
/// </summary>
public sealed record ScheduleTrial(Guid? ThreadId, Guid? RunId, string? Problem)
{
    public static ScheduleTrial NotFound { get; } = new(null, null, null);
}

/// <summary>
/// Sends one due schedule, inside a tenant scope as the schedule's owner in the schedule's space. The schedule's
/// message is stored and its run queued exactly as a person's message is (<see cref="RunService.PostMessage"/>), in one
/// transaction that also writes what happened and the next time it is due. From there the run is an ordinary run.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>The scheduler claimed the schedule by moving its <c>next_run_at</c> to the end of its claim. Nothing is sent
/// unless the locked row still holds that claim, so a schedule changed, turned off, removed, or claimed again since
/// is left alone, and a schedule is sent once for each time it is due.</item>
/// <item>A paused bot sends nothing; the schedule stays on and is due again at its next time. A removed bot, or an
/// owner who has left the space, sends nothing, and the schedule is turned off: it could never send again.</item>
/// <item>The message is the owner's, marked as sent by the schedule, so a run takes it as the owner's like any other.
/// When the conversation already has a run under way, it waits for that run to end and then starts the next one, which
/// is triggered by the schedule as well. A schedule holds one such waiting message at a time: when its earlier one still
/// waits, a later due time stores nothing and says so.</item>
/// <item>A send that throws rolls back, so <see cref="RecordFailure"/> writes what happened in a second, short
/// transaction. A due time is tried <see cref="TriesPerDueTime"/> times, each when the last claim runs out; then the
/// schedule moves on to its next time, stays on, and runs again by itself once the cause is gone.</item>
/// </list>
/// </remarks>
public sealed class ScheduleFiring(
    BotScheduleRepository schedules,
    BotRepository bots,
    AccountRepository accounts,
    ThreadRepository threads,
    MessageRepository messages,
    RunRepository runs,
    ThreadLine line,
    TenantScope scope,
    RunSignal signal,
    RunEventHub hub,
    UserSignalHub signals,
    PolicyService policies,
    FileService files,
    ISecretVault vault,
    TimeProvider time,
    ILogger<ScheduleFiring> logger)
{
    #region Private Fields

    private const int TitleLength = 80;

    /// <summary>How many times one due time is tried. This bounds the server's retry of its own failure, so it is no setting.</summary>
    private const int TriesPerDueTime = 3;

    /// <summary>How long a schedule with a time zone this server does not know waits before it is looked at again.</summary>
    private static readonly TimeSpan zoneRetry = TimeSpan.FromHours(1);

    #endregion

    #region Public Methods

    /// <summary>
    /// Sends the schedule if it still holds the claim that ends at <paramref name="claimUntil"/>. Null when it does
    /// not, and nothing was done.
    /// </summary>
    public async Task<ScheduleFire?> Fire(Guid scheduleId, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        BotSchedule schedule;
        ScheduleFire fire;

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await schedules.LockSchedule(scheduleId, cancellationToken) is not { } locked || locked.NextRunAt != claimUntil)
            {
                return null;
            }

            schedule = locked;
            var now = time.GetUtcNow();
            fire = await Decide(schedule, now, cancellationToken);
            await work.Commit(cancellationToken);
        }

        Publish(schedule.SpaceId, schedule.OwnerUserId, fire, schedule.ThreadMode is ScheduleThreadMode.OnlyWhenNeeded or ScheduleThreadMode.DailyReview);
        logger.LogInformation(
            "Schedule {ScheduleId} of bot {BotId} was due: {Outcome}; run {RunId}",
            schedule.Id,
            schedule.BotId,
            fire.Outcome,
            fire.Queued?.Run.Id);
        return fire;
    }

    /// <summary>
    /// Writes that sending the schedule failed, in a new scope, after the failed transaction has rolled back. Does
    /// nothing unless the schedule still holds the claim that ends at <paramref name="claimUntil"/>, so a schedule a
    /// person changed in between is not overwritten. The first tries of a due time keep the claim, so it is tried again
    /// when the claim runs out; the last moves the schedule to its next time and starts the count again.
    /// </summary>
    public async Task RecordFailure(Guid scheduleId, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);

        if (await schedules.LockSchedule(scheduleId, cancellationToken) is not { } schedule || schedule.NextRunAt != claimUntil)
        {
            return;
        }

        var now = time.GetUtcNow();
        schedule.FailedAttempts += 1;
        var tries = schedule.FailedAttempts;
        schedule.LastRunAt = now;
        schedule.LastRunId = null;
        schedule.LastOutcome = ScheduleOutcome.SendFailed;

        if (schedule.FailedAttempts >= TriesPerDueTime)
        {
            schedule.FailedAttempts = 0;
            schedule.NextRunAt = ScheduleService.NextOccurrence(schedule, now);
        }

        await work.Commit(cancellationToken);
        logger.LogWarning("Schedule {ScheduleId} of bot {BotId} could not be sent, try {Tries} of {Allowed}", schedule.Id, schedule.BotId, tries, TriesPerDueTime);
    }

    /// <summary>
    /// Sends the schedule's message once now, for the person who asked, as an ordinary run of theirs: their message,
    /// marked as sent by the schedule, in a conversation of theirs chosen by the schedule's thread mode, answered by a
    /// run that acts for them. Never for the schedule's owner, whose notes and conversations stay theirs. The schedule
    /// itself is not touched: its next time, its last run, and its claim stay as they are. Only owners and admins reach
    /// this, and the prompt was written by one, so it is the space's own instruction, like the bot's, not text from
    /// outside the space.
    /// </summary>
    public async Task<ScheduleTrial> RunOnce(Guid botId, Guid scheduleId, Guid userId, CancellationToken cancellationToken)
    {
        BotSchedule schedule;
        ScheduleFire fire;

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await bots.FindBot(botId, cancellationToken) is not { Status: not BotStatus.Removed } bot
                || await schedules.FindSchedule(botId, scheduleId, cancellationToken) is not { } found)
            {
                return ScheduleTrial.NotFound;
            }

            if (bot.Status is BotStatus.Paused)
            {
                return new ScheduleTrial(null, null, $"{bot.Name} is paused, so its routines do not run. Resume it first.");
            }

            schedule = found;
            fire = await Send(schedule, userId, time.GetUtcNow(), cancellationToken, trial: true);
            await work.Commit(cancellationToken);
        }

        Publish(schedule.SpaceId, userId, fire);
        logger.LogInformation("Schedule {ScheduleId} of bot {BotId} was run once by hand; run {RunId}", schedule.Id, schedule.BotId, fire.Queued?.Run.Id);
        return new ScheduleTrial(fire.ThreadId, fire.Queued?.Run.Id, null);
    }

    /// <summary>
    /// Handles one call to a call routine's address, inside a tenant scope as the routine's owner in the routine's space,
    /// which <c>sys.find_call_routine</c> named. True when the call started the routine: its prompt is sent with the
    /// call's body attached as material from outside, exactly as a due time sends a time routine. False for every
    /// refusal, which the caller answers alike.
    /// </summary>
    /// <remarks>
    /// <list type="bullet">
    /// <item>The header secret or signature is verified before locking the schedule for firing. A signed call's
    /// size, signature format, and timestamp are checked before revealing the signing key.</item>
    /// <item>Under the lock, current authentication settings must still match the verified settings. What stops a matched call that the routine's admins should see (the owner left or
    /// is no longer an owner or admin, the bot was removed or paused, the hourly rate) is written as its last outcome.</item>
    /// <item>A call that would queue nothing is refused, not answered as started: when the conversation already holds
    /// this routine's earlier message, the body would be dropped.</item>
    /// </list>
    /// </remarks>
    public async Task<bool> ReceiveCall(
        Guid scheduleId, string? presentedSecret, CallBody body, CancellationToken cancellationToken,
        Func<string, string?>? header = null)
    {
        BotSchedule schedule;
        CallResult result;
        var presentedHash = ScheduleService.HashCallSecret(presentedSecret ?? string.Empty);

        await using (var work = await scope.Begin(cancellationToken))
        {
            var found = await schedules.FindEnabledCall(scheduleId, cancellationToken);
            var stored = found?.CallSecretHash;
            var secretMatches = CryptographicOperations.FixedTimeEquals(presentedHash, stored ?? RoutineCalls.UnmatchableHash);
            if (found is null)
            {
                return false;
            }

            var limits = await policies.GetCalls(found.SpaceId, cancellationToken);
            if (body.TooLarge || body.Bytes > limits.MaxBodyBytes)
            {
                return false;
            }

            CallSignatureResult? signature = null;
            var verifiedSecret = presentedSecret;
            if (found.CallSigningSecretId is { } secretId)
            {
                (signature, verifiedSecret) = await VerifySigned(found, secretId, body, header, time.GetUtcNow(),
                    cancellationToken);
                if (signature is not { Verified: true, DeliveryId: not null })
                {
                    return false;
                }
            }
            else if (!secretMatches)
            {
                return false;
            }

            if (await schedules.LockSchedule(scheduleId, cancellationToken) is not
                { Trigger: ScheduleTrigger.Call, Enabled: true } locked)
            {
                return false;
            }

            schedule = locked;
            var now = time.GetUtcNow();
            var signed = signature is not null && schedule.CallSigningSecretId == found.CallSigningSecretId
                && schedule.CallAuthJson == found.CallAuthJson;
            var headerSecret = signature is null && schedule.CallSecretHash is { } hash
                && CryptographicOperations.FixedTimeEquals(presentedHash, hash);
            if (!signed && !headerSecret)
            {
                return false;
            }

            result = await ReceiveVerified(schedule, signature, verifiedSecret!, body, limits, now, cancellationToken);
            await work.Commit(cancellationToken);
        }

        if (result.Fire is { } fire)
        {
            Publish(schedule.SpaceId, schedule.OwnerUserId, fire,
                schedule.ThreadMode is ScheduleThreadMode.OnlyWhenNeeded or ScheduleThreadMode.DailyReview);
            logger.LogInformation(
                "Call routine {ScheduleId} of bot {BotId} was called: {Outcome}; run {RunId}",
                schedule.Id,
                schedule.BotId,
                fire.Outcome,
                fire.Queued?.Run.Id);
        }

        return result.Accepted;
    }

    /// <summary>
    /// Handles one email to an email routine's address, inside the routine's own tenant scope as its owner. True when the
    /// message started the routine, repeated an earlier one, or was logged against it. A message that names no routine
    /// never reaches here.
    /// </summary>
    /// <remarks>
    /// <list type="bullet">
    /// <item>The address hash is checked again under the lock, so an address replaced since the lookup starts nothing
    /// at once.</item>
    /// <item>The attachments are stored between two short transactions, so no tenant transaction is held while bytes are
    /// written, and a message that was dropped or is a repeat stores nothing.</item>
    /// <item>A message that would queue nothing is refused, not answered as started: when the conversation already holds
    /// this routine's earlier message, the body would be dropped.</item>
    /// </list>
    /// </remarks>
    public async Task<MailOutcome> ReceiveMail(
        Guid scheduleId, string addressHash, MailMessage message, CancellationToken cancellationToken)
    {
        Guid threadId;
        Guid spaceId;
        Guid ownerUserId;
        var presented = Convert.FromHexString(addressHash);

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await schedules.LockSchedule(scheduleId, cancellationToken) is not
                { Trigger: ScheduleTrigger.Email, Enabled: true } schedule
                || !MailAddress.Matches(schedule.EmailKeyHash, presented))
            {
                return MailOutcome.Handled;
            }

            spaceId = schedule.SpaceId;
            ownerUserId = schedule.OwnerUserId;

            if (await DecideMail(schedule, message, time.GetUtcNow(), count: true, cancellationToken) is not null)
            {
                await work.Commit(cancellationToken);
                return MailOutcome.Handled;
            }

            threadId = (await OpenThread(schedule, ownerUserId, time.GetUtcNow(), automatic: true, cancellationToken)).Id;
            await work.Commit(cancellationToken);
        }

        var attached = await SaveAttachments(threadId, message, ownerUserId, cancellationToken);
        ScheduleFire? fire = null;
        var quiet = false;

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await schedules.LockSchedule(scheduleId, cancellationToken) is not
                { Trigger: ScheduleTrigger.Email, Enabled: true } schedule
                || !MailAddress.Matches(schedule.EmailKeyHash, presented))
            {
                return MailOutcome.Handled;
            }

            var now = time.GetUtcNow();
            quiet = schedule.ThreadMode is ScheduleThreadMode.OnlyWhenNeeded or ScheduleThreadMode.DailyReview;

            if (await DecideMail(schedule, message, now, count: false, cancellationToken) is not null)
            {
                await work.Commit(cancellationToken);
                return MailOutcome.Handled;
            }

            var delivery = new RoutineDelivery
            {
                SpaceId = schedule.SpaceId,
                ScheduleId = schedule.Id,
                DeliveryId = message.MessageId,
                ReceivedAt = now,
                BodyBytes = message.SizeBytes,
            };
            var sent = await SendMail(schedule, threadId, message, attached, now, cancellationToken);

            if (sent.Outcome is ScheduleOutcome.StillWaiting)
            {
                await LogMail(schedule, delivery, RoutineDeliveryOutcome.Refused, "An earlier email is still waiting.", cancellationToken);
                schedule.CallsRefusedToday += 1;
                schedule.LastRunAt = now;
                schedule.LastRunId = null;
                schedule.LastOutcome = ScheduleOutcome.StillWaiting;
                await work.Commit(cancellationToken);
                return MailOutcome.Transient;
            }

            delivery.Outcome = RoutineDeliveryOutcome.Started;
            delivery.RunId = sent.Queued?.Run.Id;
            schedules.AddDelivery(delivery);

            schedule.LastRunAt = now;
            schedule.LastOutcome = sent.Outcome;
            schedule.LastRunId = sent.Queued?.Run.Id;
            schedule.CallsThisHour += 1;
            schedule.CallsStartedToday += 1;
            fire = sent;
            await work.Commit(cancellationToken);
        }

        if (fire is { } started)
        {
            Publish(spaceId, ownerUserId, started, quiet);
            logger.LogInformation(
                "Email routine {ScheduleId} was emailed: {Outcome}; run {RunId}",
                scheduleId,
                started.Outcome,
                started.Queued?.Run.Id);
        }

        return MailOutcome.Handled;
    }

    #endregion

    #region Mail

    /// <summary>
    /// Writes what the message comes to before it starts: a delivery that was dropped, refused, capped, or repeated.
    /// Null when the routine may start it. Both short transactions call this, so the second sees a change made in
    /// between; only the first counts the delivery for the day.
    /// </summary>
    private async Task<bool?> DecideMail(
        BotSchedule schedule, MailMessage message, DateTimeOffset now, bool count, CancellationToken cancellationToken)
    {
        var limits = await policies.GetMail(schedule.SpaceId, cancellationToken);

        if (count)
        {
            var databaseNow = await schedules.ReadDatabaseClock(cancellationToken);
            Count(schedule, DateOnly.FromDateTime(databaseNow.UtcDateTime));
            await schedules.PurgeDeliveries(
                schedule.SpaceId, schedule.Id, policies.RoutineDeliveryCutoff(now), cancellationToken);
        }

        var delivery = Delivery(schedule, message, now);

        if (!schedule.AcceptingCalls)
        {
            return await LogMail(schedule, delivery, RoutineDeliveryOutcome.Refused,
                "This routine has stopped accepting email.", cancellationToken);
        }

        if (await Repeated(schedule, delivery, now, cancellationToken))
        {
            return true;
        }

        if (MailAddress.LocalPartOf(message.From) is null)
        {
            return await LogMail(schedule, delivery, RoutineDeliveryOutcome.Dropped,
                "The sender is not one usable address.", cancellationToken);
        }

        if (schedule.EmailSenderRule is EmailSenderRule.ListedSenders
            && !MailAddress.Allows(schedule.EmailSenders, message.From))
        {
            return await LogMail(schedule, delivery, RoutineDeliveryOutcome.Dropped,
                "The sender is not on this routine's list.", cancellationToken);
        }

        if (await JudgeMail(schedule, message, limits, cancellationToken) is { } refusal)
        {
            RefuseMail(schedule, refusal, now);
            return await LogMail(schedule, delivery, RoutineDeliveryOutcome.Refused, refusal.Reason, cancellationToken);
        }

        var cap = limits.DailyCap(schedule.MaxCallsPerDay);
        return cap < int.MaxValue && schedule.CallsStartedToday >= cap
            ? await LogMail(schedule, delivery, RoutineDeliveryOutcome.Capped,
                "This routine has reached its daily limit.", cancellationToken)
            : null;
    }

    /// <summary>Counts a message the routine already started as a repeat, and returns true so it starts nothing again.</summary>
    private async Task<bool> Repeated(BotSchedule schedule, RoutineDelivery delivery, DateTimeOffset now, CancellationToken cancellationToken)
    {
        if (delivery.DeliveryId is not { } messageId
            || await schedules.FindKeyDelivery(schedule.SpaceId, schedule.Id, messageId, null, cancellationToken) is not { } key)
        {
            return false;
        }

        key.RepeatCount += 1;
        key.LastRepeatedAt = now;
        schedule.CallsRepeatedToday += 1;
        return true;
    }

    /// <summary>Writes a delivery that started nothing, and trims the log. Always true, so it reads as a decision.</summary>
    private async Task<bool> LogMail(
        BotSchedule schedule, RoutineDelivery delivery, RoutineDeliveryOutcome outcome, string reason,
        CancellationToken cancellationToken)
    {
        delivery.Outcome = outcome;
        delivery.Reason = reason;
        schedules.AddDelivery(delivery);
        await schedules.TrimLogDeliveries(delivery.SpaceId, delivery.ScheduleId, cancellationToken);
        return true;
    }

    private static RoutineDelivery Delivery(BotSchedule schedule, MailMessage message, DateTimeOffset now) => new()
    {
        SpaceId = schedule.SpaceId,
        ScheduleId = schedule.Id,
        DeliveryId = message.MessageId,
        ReceivedAt = now,
        BodyBytes = message.SizeBytes,
    };

    /// <summary>
    /// Why an email with a matching address does not start the routine, or null when it does. A message past the
    /// server's size or attachment limit is refused with no outcome written. An owner who left, or a removed bot, turns
    /// the routine off as it does a time routine; an owner who is no longer an owner or admin, and a paused bot, leave it
    /// on. Each of those is written as the last outcome, so the space's admins see why email stopped.
    /// </summary>
    private async Task<MailRefusal?> JudgeMail(
        BotSchedule schedule, MailMessage message, MailLimits limits, CancellationToken cancellationToken)
    {
        if (message.SizeBytes > limits.MaxMessageBytes)
        {
            return new MailRefusal(null, TurnOff: false, "The email was larger than this server allows.");
        }

        if (message.Attachments.Count > limits.MaxAttachments)
        {
            return new MailRefusal(null, TurnOff: false, "The email carried more attachments than this server allows.");
        }

        if (await FindGone(schedule, cancellationToken) is { } gone)
        {
            return new MailRefusal(gone.Outcome, TurnOff: true, MailReason(gone.Outcome));
        }

        if (await accounts.FindRole(schedule.SpaceId, schedule.OwnerUserId, cancellationToken) is not (MembershipRole.Owner or MembershipRole.Admin))
        {
            return new MailRefusal(ScheduleOutcome.OwnerNotAdmin, TurnOff: false,
                "The person who made this routine can no longer edit the bot.");
        }

        return await bots.FindBot(schedule.BotId, cancellationToken) is { Status: BotStatus.Paused }
            ? new MailRefusal(ScheduleOutcome.BotPaused, TurnOff: false, "The bot is paused.")
            : null;
    }

    private static string MailReason(ScheduleOutcome? outcome) => outcome switch
    {
        ScheduleOutcome.OwnerLeft => "The person who made this routine left the space.",
        ScheduleOutcome.BotRemoved => "The bot was removed.",
        _ => "The routine could not accept the email.",
    };

    private static void RefuseMail(BotSchedule schedule, MailRefusal refusal, DateTimeOffset now)
    {
        schedule.CallsRefusedToday += 1;

        if (refusal.Outcome is not { } outcome)
        {
            return;
        }

        schedule.LastRunAt = now;
        schedule.LastRunId = null;
        schedule.LastOutcome = outcome;

        if (refusal.TurnOff)
        {
            schedule.Enabled = false;
        }
    }

    /// <summary>
    /// Stores the message's attachments against the conversation its message goes to, outside any tenant transaction,
    /// through the same upload path a person's attachment takes, so the size, quota, type, and bot checks all apply. An
    /// attachment the path refuses is left out of the message, which still starts.
    /// </summary>
    private async Task<List<FilePart>> SaveAttachments(
        Guid threadId, MailMessage message, Guid ownerUserId, CancellationToken cancellationToken)
    {
        List<FilePart> attached = [];

        foreach (var attachment in message.Attachments)
        {
            if (attachment.Content.Length == 0)
            {
                continue;
            }

            var upload = await files.Upload(
                threadId,
                attachment.FileName,
                new MemoryStream(attachment.Content.ToArray(), writable: false),
                attachment.Content.Length,
                ownerUserId,
                cancellationToken);

            if (upload.File is { } stored)
            {
                attached.Add(new FilePart(stored.Id, stored.Name, stored.ContentType, stored.Size, stored.Preview));
            }
        }

        return attached;
    }

    private static string SenderLabel(MailMessage message) =>
        string.IsNullOrWhiteSpace(message.FromName) ? message.From : $"{message.FromName} <{message.From}>";

    /// <summary>
    /// Sends the routine's message with the email attached as quoted outside material, and queues the run that answers
    /// it, unless one is already under way in that conversation.
    /// </summary>
    private async Task<ScheduleFire> SendMail(
        BotSchedule schedule, Guid threadId, MailMessage message, IReadOnlyList<FilePart> attachments,
        DateTimeOffset now, CancellationToken cancellationToken)
    {
        var thread = await threads.GetThreadForUpdate(threadId, cancellationToken)
            ?? throw new InvalidOperationException($"The conversation of routine {schedule.Id} cannot be locked.");
        var busy = await runs.FindActiveRun(thread.Id, cancellationToken) is not null;

        if (busy && await messages.HasPendingFromSchedule(thread.Id, schedule.Id, cancellationToken))
        {
            return new ScheduleFire(ScheduleOutcome.StillWaiting, thread.Id, null);
        }

        var body = new EmailBodyPart(
            SenderLabel(message),
            message.Subject,
            message.Text,
            [.. attachments.Select(file => file.Name)]);
        List<MessagePart> parts = [new TextPart(schedule.Prompt), body, .. attachments];
        var sent = new Message
        {
            Role = MessageRole.User,
            AuthorUserId = schedule.OwnerUserId,
            ScheduleId = schedule.Id,
            Parts = parts,
            CreatedAt = now,
        };
        thread.LastActivityAt = now;

        if (busy)
        {
            messages.AddPending(thread, sent);
            return new ScheduleFire(ScheduleOutcome.WaitingForReply, thread.Id, null);
        }

        await messages.AppendMessages(thread, [sent], cancellationToken);
        return new ScheduleFire(ScheduleOutcome.Started, thread.Id,
            await line.Queue(thread, sent, schedule.OwnerUserId, cancellationToken));
    }

    #endregion

    #region Private Methods

    private async Task<(CallSignatureResult? Signature, string? Secret)> VerifySigned(
        BotSchedule schedule, Guid secretId, CallBody body, Func<string, string?>? header, DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var auth = CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson)
            ?? throw new InvalidOperationException("The signing configuration for the routine is missing.");
        var (prepared, _) = CallSignature.Prepare(auth, header ?? (_ => null), now);
        if (prepared is null)
        {
            return (null, null);
        }

        var secret = await vault.Reveal(secretId, cancellationToken);
        return (CallSignature.Verify(auth, secret, body.Raw, prepared), secret);
    }


    private async Task<CallResult> ReceiveVerified(
        BotSchedule schedule, CallSignatureResult? signature, string secret, CallBody body, CallLimits limits,
        DateTimeOffset now, CancellationToken cancellationToken)
    {
        var databaseNow = await schedules.ReadDatabaseClock(cancellationToken);
        Count(schedule, DateOnly.FromDateTime(databaseNow.UtcDateTime));
        var cutoff = policies.RoutineDeliveryCutoff(now);
        await schedules.PurgeDeliveries(schedule.SpaceId, schedule.Id, cutoff, cancellationToken);

        var auth = CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson);
        var deliveryId = SafeDeliveryId(signature?.DeliveryId, schedule.CallKey!, secret);
        var eventKind = signature?.EventKind is { } kind
            ? BoundEventKind(RedactCallValues(kind, schedule.CallKey!, secret))
            : null;
        var delivery = new RoutineDelivery
        {
            SpaceId = schedule.SpaceId,
            ScheduleId = schedule.Id,
            DeliveryId = deliveryId,
            EventKind = eventKind,
            ReceivedAt = now,
            BodyBytes = body.Bytes,
        };
        var (result, insert) = await DecideDelivery(
            schedule, delivery, signature, auth, secret, body, limits, now, cancellationToken);
        if (insert)
        {
            schedules.AddDelivery(delivery);
            if (delivery.Outcome is RoutineDeliveryOutcome.Refused or RoutineDeliveryOutcome.Capped
                or RoutineDeliveryOutcome.RateLimited)
            {
                await schedules.TrimLogDeliveries(delivery.SpaceId, delivery.ScheduleId, cancellationToken);
            }
        }

        return result;
    }


    private async Task<(CallResult Result, bool Insert)> DecideDelivery(
        BotSchedule schedule, RoutineDelivery delivery, CallSignatureResult? signature, RoutineCallAuth? auth,
        string secret, CallBody body, CallLimits limits, DateTimeOffset now, CancellationToken cancellationToken)
    {
        // Raw body signatures do not cover headers, so also match the authenticated bytes.
        var signedBodyHash = auth?.SignedContent == "body" ? signature?.AuthenticatedContentId : null;
        var deliveryId = delivery.DeliveryId;
        if (!schedule.AcceptingCalls)
        {
            Refuse(schedule, new CallRefusal(null, TurnOff: false), now);
            delivery.Outcome = RoutineDeliveryOutcome.Refused;
            delivery.Reason = "This routine has stopped accepting calls.";
            return (new(false), true);
        }

        if (auth is not null && deliveryId is not null
            && await schedules.FindKeyDelivery(
                schedule.SpaceId, schedule.Id, deliveryId, signedBodyHash, cancellationToken) is { } key)
        {
            key.RepeatCount += 1;
            key.LastRepeatedAt = now;
            schedule.CallsRepeatedToday += 1;
            return (new(true), false);
        }

        if (auth is not null && !EventFilter.Matches(CallSettings.Read<RoutineEventFilter>(schedule.EventFilterJson),
                signature?.EventKind, auth.RepositoryPointer, auth.LabelPointer, body.Raw))
        {
            schedule.CallsFilteredToday += 1;
            delivery.SignedBodyHash = signedBodyHash;
            delivery.Outcome = RoutineDeliveryOutcome.Filtered;
            return (new(true), true);
        }

        if (await Judge(schedule, body, limits, cancellationToken) is { } refusal)
        {
            Refuse(schedule, refusal, now);
            delivery.Outcome = RoutineDeliveryOutcome.Refused;
            delivery.Reason = refusal.Outcome switch
            {
                ScheduleOutcome.OwnerLeft => "The person who made this routine left the space.",
                ScheduleOutcome.OwnerNotAdmin => "The person who made this routine can no longer edit the bot.",
                ScheduleOutcome.BotRemoved => "The bot was removed.",
                ScheduleOutcome.BotPaused => "The bot is paused.",
                _ => "The routine could not accept the call.",
            };
            return (new(false), true);
        }

        if (JudgeRate(schedule, limits, now) is { } rateRefusal)
        {
            Refuse(schedule, rateRefusal, now);
            delivery.Outcome = RoutineDeliveryOutcome.RateLimited;
            return (new(false), true);
        }

        var cap = limits.DailyCap(schedule.MaxCallsPerDay);
        if (cap < int.MaxValue && schedule.CallsStartedToday >= cap)
        {
            delivery.Outcome = RoutineDeliveryOutcome.Capped;
            return (new(true), true);
        }

        var text = RedactCallValues(body.Text, schedule.CallKey!, secret);
        var material = deliveryId is null ? text : $"""
            Event kind: {delivery.EventKind ?? "Unspecified"}
            Delivery id: {deliveryId}

            {text}
            """;
        delivery.SignedBodyHash = signedBodyHash;
        var result = await StartCall(schedule, material, now, cancellationToken);
        if (!result.Accepted)
        {
            delivery.SignedBodyHash = null;
            delivery.Outcome = RoutineDeliveryOutcome.Refused;
            delivery.Reason = "An earlier call is still waiting.";
            return (result, true);
        }

        delivery.Outcome = RoutineDeliveryOutcome.Started;
        delivery.RunId = result.Fire?.Queued?.Run.Id;
        return (result, true);
    }


    private static string BoundEventKind(string kind)
    {
        var limit = RoutineDelivery.MaxEventKindLength;
        if (kind.Length <= limit)
        {
            return kind;
        }

        return kind[..(char.IsHighSurrogate(kind[limit - 1]) ? limit - 1 : limit)];
    }


    private static string? SafeDeliveryId(string? deliveryId, string key, string secret) =>
        deliveryId is not null && RedactCallValues(deliveryId, key, secret) != deliveryId
            ? Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(deliveryId)))
            : deliveryId;


    private static string RedactCallValues(string text, string key, string secret) =>
        text.Replace($"{RoutineCallPaths.Prefix}{key}", "[redacted]", StringComparison.Ordinal)
            .Replace(key, "[redacted]", StringComparison.Ordinal)
            .Replace(secret, "[redacted]", StringComparison.Ordinal);


    private async Task<CallResult> StartCall(BotSchedule schedule, string text, DateTimeOffset now, CancellationToken cancellationToken)
    {
        var fire = await Send(schedule, schedule.OwnerUserId, now, cancellationToken, body: new CallBodyPart(text));
        schedule.LastRunAt = now;
        schedule.LastOutcome = fire.Outcome;
        schedule.LastRunId = fire.Queued?.Run.Id;

        if (fire.Outcome is ScheduleOutcome.StillWaiting)
        {
            schedule.CallsRefusedToday += 1;
            logger.LogInformation("A call to routine {ScheduleId} of bot {BotId} was refused: its earlier message still waits",
                schedule.Id, schedule.BotId);
            return new(false);
        }

        schedule.CallsThisHour += 1;
        schedule.CallsStartedToday += 1;
        return new(true, fire);
    }

    /// <summary>
    /// Why a call with the right secret does not start the routine, or null when it does. A body past the space's
    /// limit is refused with no outcome written. An owner who left, or a removed bot, turns the routine off as it does a
    /// time routine; an owner who is no longer an owner or admin, a paused bot, and a call past the hourly rate leave it
    /// on. Each of those is written as the last outcome, so the space's admins see why calls stopped.
    /// </summary>
    private async Task<CallRefusal?> Judge(
        BotSchedule schedule, CallBody body, CallLimits limits, CancellationToken cancellationToken)
    {
        if (body.TooLarge || body.Bytes > limits.MaxBodyBytes)
        {
            return new CallRefusal(null, TurnOff: false);
        }

        if (await FindGone(schedule, cancellationToken) is { } gone)
        {
            return new CallRefusal(gone.Outcome, TurnOff: true);
        }

        if (await accounts.FindRole(schedule.SpaceId, schedule.OwnerUserId, cancellationToken) is not (MembershipRole.Owner or MembershipRole.Admin))
        {
            return new CallRefusal(ScheduleOutcome.OwnerNotAdmin, TurnOff: false);
        }

        if (await bots.FindBot(schedule.BotId, cancellationToken) is { Status: BotStatus.Paused })
        {
            return new CallRefusal(ScheduleOutcome.BotPaused, TurnOff: false);
        }

        return null;
    }

    private static CallRefusal? JudgeRate(BotSchedule schedule, CallLimits limits, DateTimeOffset now)
    {
        if (schedule.CallHourStartedAt is not { } started || now - started >= TimeSpan.FromHours(1))
        {
            schedule.CallHourStartedAt = now;
            schedule.CallsThisHour = 0;
        }

        return schedule.CallsThisHour >= limits.MaxPerRoutinePerHour ? new CallRefusal(ScheduleOutcome.CallsOverRate, TurnOff: false) : null;
    }

    /// <summary>Counts a refused call on the routine and writes why, when the reason is one its admins should see.</summary>
    private static void Refuse(BotSchedule schedule, CallRefusal refusal, DateTimeOffset now)
    {
        schedule.CallsRefusedToday += 1;

        if (refusal.Outcome is not { } outcome)
        {
            return;
        }

        schedule.LastRunAt = now;
        schedule.LastRunId = null;
        schedule.LastOutcome = outcome;

        if (refusal.TurnOff)
        {
            schedule.Enabled = false;
        }
    }

    /// <summary>Counts a call on the routine, starting the day's counts again on a new day in UTC.</summary>
    private static void Count(BotSchedule schedule, DateOnly today)
    {
        if (schedule.CallsDay is not { } storedDay || today > storedDay)
        {
            schedule.CallsDay = today;
            schedule.CallsToday = 0;
            schedule.CallsStartedToday = 0;
            schedule.CallsFilteredToday = 0;
            schedule.CallsRefusedToday = 0;
            schedule.CallsRepeatedToday = 0;
        }

        schedule.CallsToday += 1;
    }

    /// <summary>
    /// What a due schedule comes to, written to the schedule. A time zone this server does not know, or no time left to
    /// run at, throws at the next time today, so each is recorded instead, before anything is sent.
    /// </summary>
    private async Task<ScheduleFire> Decide(BotSchedule schedule, DateTimeOffset now, CancellationToken cancellationToken)
    {
        var gone = await FindGone(schedule, cancellationToken);

        if (gone is not null)
        {
            schedule.Enabled = false;
            Record(schedule, gone, now, ScheduleService.NextOccurrence(schedule, now));
            return gone;
        }

        if (!TimeZoneInfo.TryFindSystemTimeZoneById(schedule.TimeZone, out _))
        {
            var unknown = new ScheduleFire(ScheduleOutcome.TimeZoneUnknown, null, null);
            Record(schedule, unknown, now, now + zoneRetry);
            return unknown;
        }

        if (ScheduleService.NextOccurrence(schedule, now) is null)
        {
            var none = new ScheduleFire(ScheduleOutcome.NoFutureTime, null, null);
            schedule.Enabled = false;
            Record(schedule, none, now, null);
            return none;
        }

        var fire = await Handle(schedule, now, cancellationToken);
        Record(schedule, fire, now, ScheduleService.NextOccurrence(schedule, now));
        return fire;
    }

    /// <summary>A schedule that can never send again: its owner left the space, or its bot was removed.</summary>
    private async Task<ScheduleFire?> FindGone(BotSchedule schedule, CancellationToken cancellationToken)
    {
        if (await accounts.FindRole(schedule.SpaceId, schedule.OwnerUserId, cancellationToken) is null)
        {
            return new ScheduleFire(ScheduleOutcome.OwnerLeft, null, null);
        }

        return await bots.FindBot(schedule.BotId, cancellationToken) is null or { Status: BotStatus.Removed }
            ? new ScheduleFire(ScheduleOutcome.BotRemoved, null, null)
            : null;
    }

    private async Task<ScheduleFire> Handle(BotSchedule schedule, DateTimeOffset now, CancellationToken cancellationToken) =>
        await bots.FindBot(schedule.BotId, cancellationToken) is { Status: BotStatus.Paused }
            ? new ScheduleFire(ScheduleOutcome.BotPaused, null, null)
            : await Send(schedule, schedule.OwnerUserId, now, cancellationToken);

    /// <summary>
    /// Stores the schedule's message for <paramref name="principalUserId"/>, and queues the run that acts for them
    /// unless a run is already under way in that conversation.
    /// </summary>
    private async Task<ScheduleFire> Send(
        BotSchedule schedule,
        Guid principalUserId,
        DateTimeOffset now,
        CancellationToken cancellationToken,
        bool trial = false,
        CallBodyPart? body = null)
    {
        var thread = await OpenThread(schedule, principalUserId, now, !trial, cancellationToken);
        var busy = await runs.FindActiveRun(thread.Id, cancellationToken) is not null;

        if (busy && await messages.HasPendingFromSchedule(thread.Id, schedule.Id, cancellationToken))
        {
            return new ScheduleFire(ScheduleOutcome.StillWaiting, thread.Id, null);
        }

        var message = new Message
        {
            Role = MessageRole.User,
            AuthorUserId = principalUserId,
            ScheduleId = schedule.Id,
            Parts = body is null ? [new TextPart(schedule.Prompt)] : [new TextPart(schedule.Prompt), body],
            CreatedAt = now,
        };
        thread.LastActivityAt = now;

        if (busy)
        {
            messages.AddPending(thread, message);
            return new ScheduleFire(ScheduleOutcome.WaitingForReply, thread.Id, null);
        }

        await messages.AppendMessages(thread, [message], cancellationToken);
        return new ScheduleFire(ScheduleOutcome.Started, thread.Id, await line.Queue(thread, message, principalUserId, cancellationToken));
    }

    /// <summary>
    /// The conversation the schedule's message goes to, tracked: a new one, private to the person it is sent for and
    /// named after the prompt, or that person's main conversation with the bot, made now if they have none, and locked
    /// as a post locks it.
    /// </summary>
    private async Task<ChatThread> OpenThread(
        BotSchedule schedule,
        Guid principalUserId,
        DateTimeOffset now,
        bool automatic,
        CancellationToken cancellationToken)
    {
        if (schedule.ThreadMode is ScheduleThreadMode.OnlyWhenNeeded or ScheduleThreadMode.DailyReview)
        {
            var quiet = automatic && schedule.ThreadMode is ScheduleThreadMode.OnlyWhenNeeded or ScheduleThreadMode.DailyReview;
            var origin = schedule.ThreadMode switch
            {
                ScheduleThreadMode.DailyReview => ThreadOrigin.DailyReview,
                _ when quiet => ThreadOrigin.RoutineCheck,
                _ => ThreadOrigin.Schedule,
            };
            var thread = new ChatThread
            {
                BotId = schedule.BotId,
                OwnerUserId = principalUserId,
                AudienceUserId = principalUserId,
                Origin = origin,
                ArchivedAt = quiet ? now : null,
                Title = origin is ThreadOrigin.DailyReview
                    ? "Daily review"
                    : ThreadService.Shorten(schedule.Prompt.Trim()[..Math.Min(schedule.Prompt.Trim().Length, TitleLength)]),
                LastActivityAt = now,
            };
            threads.Add(thread);
            return thread;
        }

        if (schedule.OwnerUserId == principalUserId && schedule.SourceThreadId is { } sourceId
            && await threads.GetThreadForUpdate(sourceId, cancellationToken) is { IsMain: false, Origin: ThreadOrigin.Chat, ArchivedAt: null } source
            && source.BotId == schedule.BotId && source.OwnerUserId == principalUserId
            && source.AudienceUserId == principalUserId)
        {
            return source;
        }

        await threads.AddMainThread(schedule.BotId, principalUserId, now, cancellationToken);
        var main = await threads.FindMainThread(schedule.BotId, principalUserId, cancellationToken)
            ?? throw new InvalidOperationException($"The main thread of bot {schedule.BotId} cannot be read by the person it is for.");
        return await threads.GetThreadForUpdate(main.Id, cancellationToken)
            ?? throw new InvalidOperationException($"Thread {main.Id} cannot be locked by the person it is for.");
    }

    /// <summary>
    /// Writes what happened and when the schedule is next due, counted from now: a schedule that missed several times
    /// is due once. A handled due time ends the count of failed tries.
    /// </summary>
    private static void Record(BotSchedule schedule, ScheduleFire fire, DateTimeOffset now, DateTimeOffset? next)
    {
        schedule.LastRunAt = now;
        schedule.LastOutcome = fire.Outcome;
        schedule.LastRunId = fire.Queued?.Run.Id;
        schedule.FailedAttempts = 0;
        schedule.NextRunAt = next;
    }

    /// <summary>Tells the workers, and the screens of the person it was sent for, once the transaction has committed.</summary>
    private void Publish(Guid spaceId, Guid principalUserId, ScheduleFire fire, bool quiet = false)
    {
        if (fire.Queued is { } queued)
        {
            hub.Publish(queued.Run.RootRunId, queued.Events);
            signal.Wake();
        }

        if (!quiet && fire.Outcome is not ScheduleOutcome.StillWaiting && fire.ThreadId is { } threadId)
        {
            signals.Publish(spaceId, principalUserId, new UserSignal(UserSignalKinds.ThreadChanged, threadId, fire.Queued?.Run.Id));
        }
    }

    #endregion

    #region Nested Types

    /// <summary>Why a call with the right secret was refused: the outcome to write, if any, and whether the routine is turned off.</summary>
    private readonly record struct CallRefusal(ScheduleOutcome? Outcome, bool TurnOff);

    /// <summary>Why an email with the right address was refused: the outcome to write, if any, whether the routine is turned off, and the words its owner sees.</summary>
    private readonly record struct MailRefusal(ScheduleOutcome? Outcome, bool TurnOff, string Reason);

    private sealed record CallResult(bool Accepted, ScheduleFire? Fire = null);

    #endregion
}
