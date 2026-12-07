namespace Drover.Contracts.Initiative;

public sealed record QuietHoursBody(string Start, string End, string TimeZone);


public sealed record DailyBudgetBody(decimal? Cost = null, long? Tokens = null);


public sealed record InitiativeKindsBody(
    bool MorningBrief = true,
    bool HeadsUp = true,
    bool ReadyDraft = true);


public sealed record InitiativeSpendBody(
    decimal? Cost,
    string Currency,
    long InputTokens,
    long OutputTokens,
    bool HasUnpricedCalls);


public sealed record PlanEntryBody(
    Guid Id,
    string List,
    string Text,
    DateTimeOffset? Due,
    string Source,
    string? SourceRef,
    DateTimeOffset UpdatedAt);


/// <summary>A read tool the person may mark as a change feed: a tool the bot may use that only reads.</summary>
public sealed record FeedChoiceBody(Guid ToolId, string Name, string Connection, bool Selected);


public sealed record PauseInitiativeRequest(bool Paused, string? TimeZone = null);


public sealed record BotInitiativeResponse(
    bool BotAllowed,
    bool DeploymentAllowed,
    string Level,
    IReadOnlyList<string> Sources,
    QuietHoursBody QuietHours,
    string BriefTime,
    DailyBudgetBody DailyBudget,
    bool BudgetSpent,
    InitiativeSpendBody Spend,
    string ActAfterUntrusted,
    IReadOnlyList<string> MutedTopics,
    InitiativeKindsBody Kinds,
    string DreamApply,
    IReadOnlyList<PlanEntryBody> Plan,
    DateTimeOffset? NextCheckAt = null,
    DateTimeOffset? NextBriefAt = null,
    DateTimeOffset? PausedUntil = null,
    DateTimeOffset? LastPassAt = null,
    IReadOnlyList<FeedChoiceBody>? ChangeFeeds = null,
    DateTimeOffset? LastBriefAt = null,
    bool? LastBriefSent = null);


public sealed record UpdateInitiativeRequest(
    string? Level,
    IReadOnlyList<string>? Sources,
    QuietHoursBody? QuietHours,
    string? BriefTime,
    DailyBudgetBody? DailyBudget,
    string? ActAfterUntrusted,
    IReadOnlyList<string>? MutedTopics,
    InitiativeKindsBody? Kinds,
    string? DreamApply,
    IReadOnlyList<Guid>? ChangeFeeds = null);


public sealed record AddPlanEntryRequest(string List, string Text, DateTimeOffset? Due = null);


public sealed record ChangePlanEntryRequest(
    string List,
    string Text,
    DateTimeOffset? Due = null,
    bool ClearDue = false);
