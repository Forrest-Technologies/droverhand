namespace Drover.Domain.Agents;

/// <summary>The active plan entries a run gives its model, bounded by the bot's memory recall allowance.</summary>
public sealed record RecalledPlan(
    IReadOnlyList<RecalledPlanEntry> Entries,
    int MaxCharacters)
{
    public bool Tainted { get; init; }
}


public sealed record RecalledPlanEntry(
    Guid Id,
    PlanList List,
    string Text,
    DateTimeOffset? Due,
    string Source,
    string? SourceRef,
    DateTimeOffset UpdatedAt);
