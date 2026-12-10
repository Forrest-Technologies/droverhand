namespace Drover.Contracts.Bots;

/// <summary>
/// A time at which a bot is sent a prompt. The time is a five-field cron expression in an IANA time zone, and the
/// thread mode is "same_thread" (the owner's main conversation or the private side chat where the bot set it up),
/// "only_when_needed" (a quiet check), or "daily_review" (a private review of recent chat).
/// Legacy "new_thread" schedules use the same destination as "same_thread".
/// <see cref="Trigger"/> is "time" (the default), "call", or "email": a call routine and an email routine have no time,
/// so their cron and time zone are not read, and they start when another system calls their address or an email reaches
/// it. An email routine needs <see cref="EmailSenderRule"/>: "listed_senders" with <see cref="EmailSenders"/>, or
/// "anyone".
/// </summary>
public sealed record BotScheduleBody(
    string? Cron,
    string? TimeZone,
    string? Prompt,
    string? ThreadMode,
    bool Enabled,
    string? Trigger = null,
    RoutineCallAuthRequest? CallAuth = null,
    RoutineEventFilter? EventFilter = null,
    int? MaxCallsPerDay = null,
    bool ClearMaxCallsPerDay = false,
    string? EmailSenderRule = null,
    IReadOnlyList<string>? EmailSenders = null)
{
    #region Public Methods

    public override string ToString() => nameof(BotScheduleBody);

    #endregion
}

/// <summary>
/// A stored schedule. <see cref="LastRunAt"/> is when it was last due and handled. <see cref="LastOutcome"/> says what
/// happened then: the run status (queued, running, waiting, completed, failed, or cancelled), "silent" for a
/// run that finished quietly, or
/// "started" when that run's conversation is private to someone other than the caller; "waiting_for_reply" when its
/// message waits for a reply under way, "still_waiting" when an earlier message of it still waits and no second one was
/// stored, "bot_paused" or "bot_removed" when nothing was sent, "owner_left" when its owner had left the space and it was
/// turned off, "send_failed" when the server could not send it and will try again, "time_zone_unknown" when this server
/// does not know its time zone, or "no_future_time" when it has no time left to run at and was turned off.
/// <see cref="LastRunId"/>, <see cref="LastThreadId"/> (the conversation of that run) and <see cref="LastReason"/> (why
/// it failed, in words) are given only to a caller who can see that conversation. A run whose conversation is still hidden has no <see cref="LastThreadId"/>.
/// A last outcome of "calls_over_rate" says a call routine was called more often in an hour than the server allows, and
/// "owner_not_admin" that a call was refused because the routine's owner is no longer an owner or admin of the space.
/// <see cref="Trigger"/> is "time", "call", or "email". A call routine's <see cref="CallPath"/> is its address on this
/// server, <c>/api/calls/{key}</c>, and <see cref="CallsToday"/> and <see cref="CallsRefusedToday"/> count the calls of
/// the day <see cref="CallsDay"/>, in UTC; an email routine shares those counts for its emails. <see cref="CallSecret"/>
/// is set only in the answer that made the secret: when a routine became a call routine or had its secret replaced. It is
/// never given again. <see cref="EmailAddress"/> is the same for an email routine's address.
/// </summary>
public sealed record BotScheduleResponse(
    Guid Id,
    Guid BotId,
    Guid OwnerUserId,
    string Cron,
    string TimeZone,
    string Prompt,
    string ThreadMode,
    bool Enabled,
    DateTimeOffset? NextRunAt,
    Guid? LastRunId = null,
    DateTimeOffset? LastRunAt = null,
    string? LastOutcome = null,
    Guid? LastThreadId = null,
    string? LastReason = null,
    string Trigger = "time",
    string? CallPath = null,
    DateOnly? CallsDay = null,
    int CallsToday = 0,
    int CallsRefusedToday = 0)
{
    #region Properties

    public string? CallSecret { get; init; }
    public RoutineCallAuth? CallAuth { get; init; }
    public RoutineEventFilter? EventFilter { get; init; }
    public bool AcceptingCalls { get; init; } = true;
    public int? MaxCallsPerDay { get; init; }
    public int? CallsADayCap { get; init; }
    public int CallsStartedToday { get; init; }
    public int CallsFilteredToday { get; init; }
    public int CallsRepeatedToday { get; init; }
    public RoutineCallRefusal? LastRefusal { get; init; }

    /// <summary>"listed_senders" or "anyone". A routine that is not started by an email leaves it at the first.</summary>
    public string EmailSenderRule { get; init; } = "listed_senders";

    /// <summary>The addresses and domains allowed to start an email routine, or null when it lists none. Never a credential.</summary>
    public IReadOnlyList<string>? EmailSenders { get; init; }

    /// <summary>
    /// An email routine's address, set only in the answer that made it or replaced it. The address is the secret, so it
    /// is never given again.
    /// </summary>
    public string? EmailAddress { get; init; }

    #endregion

    #region Public Methods

    /// <summary>Names the type only, so a logged answer never prints the secret it may hold.</summary>
    public override string ToString() => nameof(BotScheduleResponse);

    #endregion
}

/// <summary>A page of the space's routines, with the last routine's id when more can be read.</summary>
public sealed record SchedulePage(IReadOnlyList<BotScheduleResponse> Schedules, Guid? Next);

/// <summary>
/// A routine run once now, for the person who asked: the conversation it went to, and the run that answers it. The
/// run is null when that conversation already had a run under way, and the message waits for it to end.
/// </summary>
public sealed record ScheduleRunOnceResponse(Guid ThreadId, Guid? RunId);

/// <summary>
/// What the routine editor may offer on this server: whether a routine may be started by a call, and the limits on one
/// (the largest body in bytes, and the most calls that start one routine in an hour), each null when there is none. An
/// email routine is offered only when <see cref="EmailDomain"/> names the mailbox's domain; it carries the largest
/// message in bytes and the most attachments, each null when there is no limit.
/// </summary>
public sealed record RoutineOptionsResponse(
    bool AllowCalls, int? MaxCallBodyBytes, int? MaxCallsPerHour, int? CallsADayCap = null, string? EmailDomain = null,
    int? MaxMailBytes = null, int? MaxMailAttachments = null);

public sealed record ScheduleAcceptingCallsBody([property: JsonRequired] bool AcceptingCalls);

public sealed record SpaceRoutineCallLimitBody([property: JsonRequired] int? MaxCallsPerDay);

public sealed record RoutineDeliveryResponse(
    Guid Id,
    DateTimeOffset ReceivedAt,
    string? EventKind,
    string? DeliveryId,
    string Outcome,
    string? Reason,
    long BodyBytes,
    Guid? RunId,
    int RepeatCount,
    DateTimeOffset? LastRepeatedAt);

public sealed record RoutineDeliveryCursor(DateTimeOffset ReceivedAt, Guid Id);

public sealed record RoutineDeliveryPage(
    IReadOnlyList<RoutineDeliveryResponse> Deliveries, int RetentionDays, RoutineDeliveryCursor? Next);

/// <summary>
/// A time to check before it is saved: a five-field cron expression in an IANA time zone. <c>ScheduleId</c> names the
/// routine being edited, so the time is not compared with that routine's own old time; null for a new one.
/// <c>Enabled</c> is whether the routine would be saved on; one saved off is not compared with the bot's others, as
/// the save would not compare it. Null reads as on.
/// </summary>
public sealed record ScheduleCheckBody(string? Cron, string? TimeZone, Guid? ScheduleId = null, bool? Enabled = null);

/// <summary>
/// What saving that time would come to: the sentence the server would refuse it with, or the next times it runs, in
/// UTC, three at most.
/// </summary>
public sealed record ScheduleCheckResponse(string? Problem, IReadOnlyList<DateTimeOffset> Next);
