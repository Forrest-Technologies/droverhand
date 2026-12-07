namespace Drover.Domain.Initiative;

public enum PlanList
{
    Goals,
    Upcoming,
    Loops,
    Ideas,
}


public sealed record PlanEntry(
    Guid Id,
    string Text,
    DateTimeOffset? Due,
    string Source,
    string? SourceRef,
    bool Tainted,
    DateTimeOffset UpdatedAt);


public sealed record PlanContent(
    IReadOnlyList<PlanEntry> Goals,
    IReadOnlyList<PlanEntry> Upcoming,
    IReadOnlyList<PlanEntry> Loops,
    IReadOnlyList<PlanEntry> Ideas)
{
    public static PlanContent Empty { get; } = new([], [], [], []);

    [JsonIgnore]
    public IReadOnlyList<PlanEntry> Entries =>
    [
        .. Goals,
        .. Upcoming,
        .. Loops,
        .. Ideas,
    ];

    public PlanContent Change(PlanList list, Func<IReadOnlyList<PlanEntry>, IReadOnlyList<PlanEntry>> change) =>
        list switch
        {
            PlanList.Goals => this with { Goals = change(Goals) },
            PlanList.Upcoming => this with { Upcoming = change(Upcoming) },
            PlanList.Loops => this with { Loops = change(Loops) },
            _ => this with { Ideas = change(Ideas) },
        };
}


/// <summary>The one game plan a bot keeps for one person.</summary>
public sealed class BotPlan : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid SpaceId { get; set; }

    public Guid BotId { get; set; }

    public Guid AudienceUserId { get; set; }

    public PlanContent Content { get; set; } = PlanContent.Empty;

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
