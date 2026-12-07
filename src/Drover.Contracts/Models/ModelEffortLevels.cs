namespace Drover.Contracts.Models;

/// <summary>
/// The reasoning effort levels an admin may set on a model, from the lowest to the highest. The server checks a
/// choice against them and each client lists them in this order, so both read the same list.
/// </summary>
public static class ModelEffortLevels
{
    #region Properties

    /// <summary>Every level, lowest first.</summary>
    public static IReadOnlyList<string> All { get; } = ["minimal", "low", "medium", "high", "xhigh", "max"];

    #endregion

    #region Public Methods

    /// <summary>
    /// The levels a model takes, in the order of <see cref="All"/>. A level a catalog reports that is not in the list
    /// follows the known ones, in the order the catalog gave it, so nothing a model takes is left out.
    /// </summary>
    public static IReadOnlyList<string> InOrder(IEnumerable<string> taken)
    {
        List<string> levels = [.. taken.Distinct(StringComparer.OrdinalIgnoreCase)];
        return
        [
            .. All.Where(known => levels.Contains(known, StringComparer.OrdinalIgnoreCase)),
            .. levels.Where(level => !All.Contains(level, StringComparer.OrdinalIgnoreCase)),
        ];
    }

    #endregion
}
