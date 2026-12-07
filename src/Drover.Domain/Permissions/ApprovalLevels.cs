namespace Drover.Domain.Permissions;

/// <summary>
/// The approval level rule from docs/architecture/04-tenancy-and-permissions.md, as pure functions: how the
/// deployment, the space and a bot narrow to one level, and which calls on a tool granted Ask a level still holds for a
/// person.
/// </summary>
public static class ApprovalLevels
{
    #region Constants

    public const string AskBeforeWritesName = "writes";

    public const string AskBeforeRiskyName = "risky";

    public const string NeverAskName = "never";

    /// <summary>The word a bot's level is given when it follows its space.</summary>
    public const string FollowSpaceName = "space";

    #endregion

    #region Properties

    /// <summary>Every level, strictest first.</summary>
    public static IReadOnlyList<ApprovalLevel> All { get; } = [ApprovalLevel.AskBeforeWrites, ApprovalLevel.AskBeforeRisky, ApprovalLevel.NeverAsk];

    #endregion

    #region Public Methods

    public static string Name(ApprovalLevel level) => level switch
    {
        ApprovalLevel.AskBeforeRisky => AskBeforeRiskyName,
        ApprovalLevel.NeverAsk => NeverAskName,
        _ => AskBeforeWritesName,
    };

    public static ApprovalLevel? Parse(string? name) => name switch
    {
        AskBeforeWritesName => ApprovalLevel.AskBeforeWrites,
        AskBeforeRiskyName => ApprovalLevel.AskBeforeRisky,
        NeverAskName => ApprovalLevel.NeverAsk,
        _ => null,
    };

    /// <summary>The stricter of two levels.</summary>
    public static ApprovalLevel Strictest(ApprovalLevel first, ApprovalLevel second) => first < second ? first : second;

    /// <summary>
    /// The level that decides for one bot. The bot's own level when it chose one, else the space's. A bot may always be
    /// stricter than its space; it may be looser only while the space has not locked its level. It is never looser than
    /// any of its ancestors (<paramref name="ancestors"/>, each its own level or null for one that follows the space),
    /// as a grant never is. Nothing is looser than <paramref name="loosestAllowed"/>, the deployment's floor. A value
    /// that is not a member counts as the strictest.
    /// </summary>
    public static ApprovalLevel Effective(
        ApprovalLevel space,
        bool spaceLocked,
        ApprovalLevel? bot,
        IEnumerable<ApprovalLevel?> ancestors,
        ApprovalLevel loosestAllowed)
    {
        var chosen = Known(bot ?? space);

        foreach (var ancestor in ancestors)
        {
            chosen = Strictest(chosen, Known(ancestor ?? space));
        }

        if (spaceLocked)
        {
            chosen = Strictest(chosen, Known(space));
        }

        return Strictest(chosen, Known(loosestAllowed));
    }

    /// <summary>
    /// True when a call on a tool granted Ask needs a person under <paramref name="level"/>. At the middle level only a
    /// risky tool does; a tool whose risk is not stated counts as risky.
    /// </summary>
    public static bool NeedsPerson(ApprovalLevel level, ToolRisk risk) =>
        Known(level) switch
        {
            ApprovalLevel.NeverAsk => false,
            ApprovalLevel.AskBeforeRisky => risk is not ToolRisk.Contained,
            _ => true,
        };

    #endregion

    #region Private Methods

    private static ApprovalLevel Known(ApprovalLevel level) => Enum.IsDefined(level) ? level : ApprovalLevel.AskBeforeWrites;

    #endregion
}
