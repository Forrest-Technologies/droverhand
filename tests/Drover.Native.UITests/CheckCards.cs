namespace Drover.Native.UITests;

/// <summary>
/// The model's turn for the card step of the screen checks: one reply that shows a checklist, a table and a board
/// through the real <c>conversation.show</c> tool. What the app's check expects of them is in
/// <c>App/AgentCardSamples.cs</c>, which both sides compile. Every word and number is a sample.
/// </summary>
internal static class CheckCards
{
    #region Private Fields

    private static readonly string[] tableColumns = ["Orders", "Product", "Period", "Region"];

    #endregion

    #region Public Methods

    public static IReadOnlyList<ModelOutput> Turn() =>
    [
        Show("sample-checklist", new
        {
            kind = "checklist",
            title = Checks.AgentCardSamples.ChecklistTitle,
            items = Enumerable.Range(1, Checks.AgentCardSamples.ChecklistItems).Select(number => new
            {
                label = Checks.AgentCardSamples.ItemLabel(number),
                state = Checks.AgentCardSamples.ItemState(number).State,
            }),
        }),
        Show("sample-table", new
        {
            kind = "table",
            title = Checks.AgentCardSamples.TableTitle,
            columns = tableColumns,
            rows = Enumerable.Range(1, Checks.AgentCardSamples.TableRows).Select(row => new[]
            {
                Checks.AgentCardSamples.Orders(row), "Blue mug", "Today", Checks.AgentCardSamples.Region(row),
            }),
        }),
        Show("sample-board", new
        {
            kind = "board",
            title = Checks.AgentCardSamples.BoardTitle,
            figures = new[]
            {
                new { value = "1,240", label = "Orders", state = (string?)null },
                new { value = "USD 18,300", label = "Takings", state = (string?)null },
                new { value = "37", label = "Returns", state = (string?)null },
                new { value = "4", label = "Late parcels", state = (string?)"attention" },
                new { value = "12", label = "Open carts", state = (string?)"ok" },
                new { value = "2.4 h", label = "Handling time", state = (string?)null },
            },
            states = new[]
            {
                new { label = "Payments", state = "ok" },
                new { label = "Sample international shipping backlog", state = "attention" },
                new { label = "Sample warehouse inventory count", state = "failed" },
            },
            rows = new[]
            {
                new { label = Checks.AgentCardSamples.BoardLinkLabel, value = (string?)"Blue mug", link = (string?)Checks.AgentCardSamples.BoardLinkAddress },
                new { label = "Slowest day", value = (string?)"Tuesday", link = (string?)null },
            },
        }),
    ];

    /// <summary>The settings that raise the card ceilings to what the samples need, as an operator may on a self-hosted server.</summary>
    public static IReadOnlyDictionary<string, string> Ceilings => new Dictionary<string, string>
    {
        ["MaxCardBytes"] = (1024 * 1024).ToString(CultureInfo.InvariantCulture),
        ["MaxCardChecklistItems"] = Checks.AgentCardSamples.ChecklistItems.ToString(CultureInfo.InvariantCulture),
        ["MaxCardTableRows"] = Checks.AgentCardSamples.TableRows.ToString(CultureInfo.InvariantCulture),
        ["MaxCardBoardFigures"] = Checks.AgentCardSamples.BoardFigures.ToString(CultureInfo.InvariantCulture),
    };

    #endregion

    #region Private Methods

    private static ToolCallOutput Show(string id, object card) =>
        new(id, "conversation_show", JsonSerializer.Serialize(card));

    #endregion
}
