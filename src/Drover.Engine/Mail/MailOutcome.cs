namespace Drover.Engine.Mail;

/// <summary>What one message from the mailbox came to on the server.</summary>
public enum MailOutcome
{
    /// <summary>
    /// The server is done with the message: it started a run, logged a drop, capped, or refused delivery, counted a
    /// repeat, named no routine, or could not read it. The mailbox may forget it.
    /// </summary>
    Handled,

    /// <summary>
    /// The server could not finish: a database, storage, or conversation wait. The message is kept and read again.
    /// </summary>
    Transient,
}
