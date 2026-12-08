namespace Drover.Domain.Bots;

/// <summary>
/// A prompt a bot is sent for its owner: on a cron schedule, when another system calls the routine's address, or when
/// an email reaches it (<see cref="Trigger"/>). The scheduler sends a time routine when <see cref="NextRunAt"/> has
/// passed, as an ordinary message that starts an ordinary run, and records what happened in the <c>Last</c> members. A
/// call routine and an email routine have no cron and no time zone (both are empty) and are never due: a call with the
/// right secret or an email to the right address sends one.
/// </summary>
public sealed class BotSchedule : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid BotId { get; set; }

    public Guid OwnerUserId { get; set; }

    public ScheduleTrigger Trigger { get; set; } = ScheduleTrigger.Time;

    /// <summary>Empty for a call routine, which has no time.</summary>
    public required string Cron { get; set; }

    public required string TimeZone { get; set; }

    public required string Prompt { get; set; }

    public ScheduleThreadMode ThreadMode { get; set; } = ScheduleThreadMode.SameThread;

    /// <summary>The private side chat where the owner asked this bot to create the schedule, if any.</summary>
    public Guid? SourceThreadId { get; set; }

    public bool Enabled { get; set; } = true;

    public DateTimeOffset? NextRunAt { get; set; }

    /// <summary>The run the schedule last started. Null when it has started none, or the last time it was due started none.</summary>
    public Guid? LastRunId { get; set; }

    /// <summary>When the schedule was last due and handled, whether or not it started a run.</summary>
    public DateTimeOffset? LastRunAt { get; set; }

    public ScheduleOutcome? LastOutcome { get; set; }

    /// <summary>How many times sending the schedule's current due time has failed. Zero once a due time is handled.</summary>
    public int FailedAttempts { get; set; }

    /// <summary>
    /// The last part of a call routine's address, <c>/api/calls/{key}</c>. Random and unique across the server. It is
    /// not the secret: knowing it alone starts nothing. Null on a time routine.
    /// </summary>
    public string? CallKey { get; set; }

    /// <summary>
    /// The SHA-256 of a call routine's secret. The secret itself is shown once when it is made and never stored. Never
    /// read by a bot, put in a response, a log, or a run event.
    /// </summary>
    public byte[]? CallSecretHash { get; set; }

    /// <summary>The signed call's verification settings as JSON. Null for the header secret form.</summary>
    public string? CallAuthJson { get; set; }

    /// <summary>The signed call's encrypted shared secret. Null for the header secret form.</summary>
    public Guid? CallSigningSecretId { get; set; }

    /// <summary>The signed call's event filter as JSON. Null lets every verified delivery start the routine.</summary>
    public string? EventFilterJson { get; set; }

    public bool AcceptingCalls { get; set; } = true;

    public int? MaxCallsPerDay { get; set; }

    /// <summary>
    /// The SHA-256 of an email routine's address local part. The full address is shown once when it is made and never
    /// stored. The hash is the lookup key <c>sys.find_email_routine</c> matches, so the plain address never reaches SQL.
    /// Null on a routine that is not started by email.
    /// </summary>
    public byte[]? EmailKeyHash { get; set; }

    /// <summary>Who may start this email routine: the senders it lists, or anyone who writes to its address.</summary>
    public EmailSenderRule EmailSenderRule { get; set; } = EmailSenderRule.ListedSenders;

    /// <summary>
    /// The addresses and domains allowed to start an email routine. An entry with an <c>@</c> is one address; anything
    /// else is a domain. Read only while <see cref="EmailSenderRule"/> is <see cref="EmailSenderRule.ListedSenders"/>.
    /// </summary>
    public string[] EmailSenders { get; set; } = [];

    /// <summary>The day, in UTC, that <see cref="CallsToday"/> and <see cref="CallsRefusedToday"/> count.</summary>
    public DateOnly? CallsDay { get; set; }

    /// <summary>How many authenticated calls reached the routine on <see cref="CallsDay"/>, refused ones included.</summary>
    public int CallsToday { get; set; }

    /// <summary>How many of <see cref="CallsToday"/> were refused.</summary>
    public int CallsRefusedToday { get; set; }

    public int CallsStartedToday { get; set; }

    public int CallsFilteredToday { get; set; }

    public int CallsRepeatedToday { get; set; }

    /// <summary>The last signed call refusal as JSON, for the routine's owner. Never returned to the caller.</summary>
    public string? LastCallRefusalJson { get; set; }

    /// <summary>When the hour that <see cref="CallsThisHour"/> counts began.</summary>
    public DateTimeOffset? CallHourStartedAt { get; set; }

    /// <summary>How many calls started the routine in the hour that began at <see cref="CallHourStartedAt"/>.</summary>
    public int CallsThisHour { get; set; }

    #endregion
}
