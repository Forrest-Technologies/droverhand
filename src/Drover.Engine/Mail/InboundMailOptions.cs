namespace Drover.Engine.Mail;

/// <summary>
/// The mailbox settings, under <c>InboundMail</c>. <see cref="Domain"/> is the domain a routine's address is made
/// under; without it this server hands out no addresses, offers no email trigger, and starts no receive loop.
/// <see cref="PollSeconds"/> is how often the loop asks the mailbox for new mail, and is never written in code.
/// </summary>
public sealed class InboundMailOptions
{
    #region Constants

    public const string Section = "InboundMail";

    /// <summary>The shortest time between two reads of the mailbox, whatever the setting says.</summary>
    public const int MinimumPollSeconds = 5;

    #endregion

    #region Properties

    /// <summary>The domain of a routine's address, such as <c>mail.example.com</c>. Empty when there is no mailbox.</summary>
    public string? Domain { get; set; }

    /// <summary>How many seconds pass between two reads of the mailbox.</summary>
    public int PollSeconds { get; set; } = 30;

    /// <summary>The most messages one read takes, so one pass cannot run on without end.</summary>
    public int BatchSize { get; set; } = 20;

    #endregion

    #region Public Methods

    /// <summary>Whether this server has a mailbox to hand out addresses from.</summary>
    public bool IsConfigured => !string.IsNullOrWhiteSpace(Domain);

    /// <summary>The time between two reads, never shorter than <see cref="MinimumPollSeconds"/>.</summary>
    public TimeSpan Interval => TimeSpan.FromSeconds(Math.Max(MinimumPollSeconds, PollSeconds));

    #endregion
}
