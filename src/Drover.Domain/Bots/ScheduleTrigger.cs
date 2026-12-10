namespace Drover.Domain.Bots;

/// <summary>What starts a routine: a time it comes due, a call to its address, or an email to its address.</summary>
public enum ScheduleTrigger
{
    /// <summary>The routine comes due on its cron expression, in its time zone.</summary>
    Time,

    /// <summary>
    /// The routine has no cron. It starts when another system calls its address with its secret, and the call's body
    /// is attached to its message as untrusted material from outside.
    /// </summary>
    Call,

    /// <summary>
    /// The routine has no cron. It starts when an email reaches its own address, and the sender, subject, body and
    /// attachments are attached to its message as untrusted material from outside.
    /// </summary>
    Email,
}
