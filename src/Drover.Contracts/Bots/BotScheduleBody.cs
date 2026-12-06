namespace Drover.Contracts.Bots;

/// <summary>
/// A time at which a bot is sent a prompt. The time is a five-field cron expression in an IANA time zone, and the
/// thread mode is "same_thread" (the owner's main conversation or the private side chat where the bot set it up),
/// "only_when_needed" (a quiet check), or "daily_review" (a private review of recent chat).
/// Legacy "new_thread" schedules use the same destination as "same_thread".
/// </summary>
public sealed record BotScheduleBody(string? Cron, string? TimeZone, string? Prompt, string? ThreadMode, bool Enabled);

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
    string? LastReason = null);

/// <summary>
/// A routine run once now, for the person who asked: the conversation it went to, and the run that answers it. The
/// run is null when that conversation already had a run under way, and the message waits for it to end.
/// </summary>
public sealed record ScheduleRunOnceResponse(Guid ThreadId, Guid? RunId);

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
