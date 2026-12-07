namespace Drover.Domain.Bots;

/// <summary>What starts a routine: a time it comes due, or a call to its address from another system.</summary>
public enum ScheduleTrigger
{
    /// <summary>The routine comes due on its cron expression, in its time zone.</summary>
    Time,

    /// <summary>
    /// The routine has no cron. It starts when another system calls its address with its secret, and the call's body
    /// is attached to its message as untrusted material from outside.
    /// </summary>
    Call,
}
