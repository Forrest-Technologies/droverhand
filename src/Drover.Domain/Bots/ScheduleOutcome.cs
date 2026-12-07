namespace Drover.Domain.Bots;

/// <summary>What happened the last time a schedule was due.</summary>
public enum ScheduleOutcome
{
    /// <summary>A run was queued for the schedule's message. The run's own status says how it went.</summary>
    Started,

    /// <summary>The conversation was busy, so the message waits for the reply under way and starts the next run.</summary>
    WaitingForReply,

    /// <summary>The bot was paused, so nothing was sent. The schedule stays on.</summary>
    BotPaused,

    /// <summary>The bot was removed, so nothing was sent and the schedule was turned off.</summary>
    BotRemoved,

    /// <summary>The schedule's owner is no longer a member of the space, so nothing was sent and the schedule was turned off.</summary>
    OwnerLeft,

    /// <summary>The server could not send the message. It tries the same due time up to three times, then waits for the next one.</summary>
    SendFailed,

    /// <summary>The conversation is busy and already holds this schedule's message from an earlier due time, so no second copy was stored.</summary>
    StillWaiting,

    /// <summary>This server does not know the schedule's time zone, so nothing was sent. The schedule stays on and is looked at again an hour later.</summary>
    TimeZoneUnknown,

    /// <summary>The schedule has no time left to run at, so nothing was sent and the schedule was turned off.</summary>
    NoFutureTime,

    /// <summary>A call routine was called more often in an hour than the server allows, so the call was refused and nothing was sent.</summary>
    CallsOverRate,

    /// <summary>
    /// A call routine's owner is still in the space but no longer an owner or admin of it, so the call was refused and
    /// nothing was sent. The routine stays on and takes calls again if the owner is made an owner or admin again.
    /// </summary>
    OwnerNotAdmin,
}
