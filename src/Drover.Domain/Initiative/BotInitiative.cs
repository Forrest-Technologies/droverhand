namespace Drover.Domain.Initiative;

public enum InitiativeLevel
{
    Off,
    Suggest,
    Draft,
    Act,
}


public enum InitiativeSource
{
    Conversations,
    Notes,
    ToolReads,
}


public enum UntrustedAction
{
    Ask,
    Allow,
}


public enum DreamApply
{
    Review,
    Auto,
}


public sealed record InitiativeQuietHours(TimeOnly Start, TimeOnly End, string TimeZone);


public sealed record InitiativeBudget(decimal? Cost = null, long? Tokens = null);


public sealed record InitiativeKinds(
    bool MorningBrief = true,
    bool HeadsUp = true,
    bool ReadyDraft = true);


/// <summary>One person's choices for how one bot may take initiative on their behalf.</summary>
public sealed class BotInitiative : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid SpaceId { get; set; }

    public Guid BotId { get; set; }

    public Guid AudienceUserId { get; set; }

    public InitiativeLevel Level { get; set; } = InitiativeLevel.Draft;

    public IReadOnlyList<InitiativeSource> Sources { get; set; } =
        [InitiativeSource.Conversations, InitiativeSource.Notes, InitiativeSource.ToolReads];

    public InitiativeQuietHours QuietHours { get; set; } = new(new(21, 0), new(7, 0), "UTC");

    public TimeOnly BriefTime { get; set; } = new(8, 0);

    public InitiativeBudget DailyBudget { get; set; } = new();

    public DateTimeOffset? NextCheckAt { get; set; }

    public DateTimeOffset? NextBriefAt { get; set; }

    public DateTimeOffset? PausedUntil { get; set; }

    /// <summary>
    /// The earliest moment a held outreach message or push of this person's may go out, kept in step with the outreach
    /// rows so the server finds the people who have something waiting. Null when nothing waits.
    /// </summary>
    public DateTimeOffset? NextOutreachAt { get; set; }

    /// <summary>When the last morning brief pass finished. Null before the first.</summary>
    public DateTimeOffset? LastBriefAt { get; set; }

    /// <summary>Whether that brief said anything. False is "Nothing needed you today". Null before the first.</summary>
    public bool? LastBriefSent { get; set; }

    /// <summary>
    /// The granted read tools the person marked as cheap change feeds. A change check reads each as the person, with no
    /// model, and a pass starts only when what they answer, or anything else the check compares, changed.
    /// </summary>
    public IReadOnlyList<Guid> ChangeFeeds { get; set; } = [];

    /// <summary>What the last change check compared, as a hash. A pass starts only when it differs from the next check's.</summary>
    public string? Fingerprint { get; set; }

    /// <summary>
    /// The plan's last change the checks have accounted for: the person's own edits are a change, and so are the edits a
    /// pass makes, which a pass must not start the next pass for.
    /// </summary>
    public DateTimeOffset? PlanSeenAt { get; set; }

    /// <summary>When the last planning pass started. A change starts a pass at most once in the deployment's pass interval.</summary>
    public DateTimeOffset? LastPassAt { get; set; }

    public UntrustedAction ActAfterUntrusted { get; set; } = UntrustedAction.Ask;

    public IReadOnlyList<string> MutedTopics { get; set; } = [];

    public InitiativeKinds Kinds { get; set; } = new();

    public DreamApply DreamApply { get; set; } = DreamApply.Review;

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
