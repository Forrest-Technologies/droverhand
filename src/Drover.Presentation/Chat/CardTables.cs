namespace Drover.Ui.Chat;

public enum CardSort
{
    Original,
    Ascending,
    Descending,
}

/// <summary>Stable sorting of a card's rows, with numeric values compared numerically.</summary>
public static class CardTables
{
    #region Private Fields

    private static readonly IComparer<string> cells = Comparer<string>.Create(Compare);

    #endregion

    #region Public Methods

    public static IReadOnlyList<IReadOnlyList<string>> Sorted(TableSpec card, int column, CardSort order)
    {
        if (column < 0 || column >= card.Columns.Count || order is CardSort.Original)
        {
            return card.Rows;
        }

        string Cell(IReadOnlyList<string> row) => column < row.Count ? row[column] : string.Empty;

        return order is CardSort.Ascending
            ? [.. card.Rows.OrderBy(Cell, cells)]
            : [.. card.Rows.OrderByDescending(Cell, cells)];
    }

    #endregion

    #region Private Methods

    private static int Compare(string left, string right)
    {
        var leftIsNumber = double.TryParse(left, NumberStyles.Float, CultureInfo.InvariantCulture, out var first) && double.IsFinite(first);
        var rightIsNumber = double.TryParse(right, NumberStyles.Float, CultureInfo.InvariantCulture, out var second) && double.IsFinite(second);
        return (leftIsNumber, rightIsNumber) switch
        {
            (true, true) => first.CompareTo(second),
            (true, false) => -1,
            (false, true) => 1,
            _ => StringComparer.CurrentCultureIgnoreCase.Compare(left, right),
        };
    }

    #endregion
}
