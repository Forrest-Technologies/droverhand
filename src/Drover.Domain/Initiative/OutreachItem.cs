namespace Drover.Domain.Initiative;

/// <summary>What an outreach message is about. The morning brief is made by the server, never named by a pass.</summary>
public enum OutreachKind
{
    HeadsUp,
    Prep,
    DraftReady,
    OpenLoop,
    Idea,
    MorningBrief,
}


/// <summary>Where one outreach stands. Held: not posted yet. Sent: posted. Dismissed: the person said not now.</summary>
public enum OutreachState
{
    Held,
    Sent,
    Dismissed,
}


/// <summary>What the person said about an outreach message they received.</summary>
public enum OutreachFeedback
{
    Useful,
    LessOfThis,
}


/// <summary>
/// One thing a bot decided to say to one person on its own: held until it is time, then posted in their main
/// conversation with the bot as a message marked <see cref="MessageMark.Initiative"/>. The row is also the memory of
/// what was said, so the same thing is not said twice in a week, a loop the person put down is not raised again until
/// it changes, and the person's answers to what they got can be counted for the next pass.
/// </summary>
public sealed class OutreachItem : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid BotId { get; set; }

    public Guid AudienceUserId { get; set; }

    public OutreachKind Kind { get; set; }

    /// <summary>One or two plain lines for the person. For a brief, the message's whole text.</summary>
    public string Text { get; set; } = string.Empty;

    /// <summary>What the item is about: a plan entry, conversation or message the pass named. Null when it named none.</summary>
    public string? Ref { get; set; }

    /// <summary>A hash of the text and the reference. Two items with one fingerprint are the same thing said twice.</summary>
    public string Fingerprint { get; set; } = string.Empty;

    public OutreachState State { get; set; } = OutreachState.Held;

    /// <summary>When the message may be posted. Null once it is posted. A time in the future, or the end of quiet hours, holds it.</summary>
    public DateTimeOffset? SendAt { get; set; }

    /// <summary>When the push for the posted message may be sent, or null when none is owed. Quiet hours hold it.</summary>
    public DateTimeOffset? PushAt { get; set; }

    /// <summary>The message in the main conversation, once posted.</summary>
    public Guid? MessageId { get; set; }

    /// <summary>For a draft, the conversation of the planning pass that holds the approval card for it.</summary>
    public Guid? DraftThreadId { get; set; }

    /// <summary>The planning pass this came from.</summary>
    public Guid? RunId { get; set; }

    /// <summary>The pass that made it had read untrusted text, so the message carries that on to the runs that read it.</summary>
    public bool Tainted { get; set; }

    public OutreachFeedback? Feedback { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset? SentAt { get; set; }

    public DateTimeOffset? DismissedAt { get; set; }

    #endregion
}
