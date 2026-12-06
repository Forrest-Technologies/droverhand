namespace Drover.Native.Checks;

/// <summary>
/// The cards the check bot shows in the card step and what the check expects to find drawn from them. The harness
/// builds the model's calls from these (<c>CheckCards.cs</c>) and the app's check reads the same values, so the two
/// cannot drift. The checklist and the table are above the defaults of the card limits on purpose: the check server
/// raises its ceilings to fit them (#880), and the step proves a list of that size is drawn a page at a time and kept
/// whole (#929). Every word and number is a sample.
/// </summary>
internal static class AgentCardSamples
{
    #region Constants

    public const string Request = "Show the sample cards.";

    public const string ChecklistTitle = "Moving the sample reports";

    public const int ChecklistItems = 200;

    public const string TableTitle = "Sample order totals";

    public const int TableRows = 1000;

    public const string BoardTitle = "How the sample shop did";

    public const int BoardFigures = 6;

    public const string BoardLinkLabel = "Top product";

    public const string BoardLinkAddress = "https://shop.example/blue-mug";

    public const string BoardLinkHost = "shop.example";

    #endregion

    #region Public Methods

    /// <summary>The label of the item at this place, counted from 1.</summary>
    public static string ItemLabel(int number) => $"Item {number}";

    /// <summary>The state the item at this place has, and so the word the checklist says for it.</summary>
    public static (string State, string Word) ItemState(int number) => (number % 4) switch
    {
        0 => ("to_do", "To do"),
        1 => ("doing", "Doing"),
        2 => ("done", "Done"),
        _ => ("failed", "Failed"),
    };

    /// <summary>
    /// The first cell of the row at this place, counted from 1. The bot's order is a shuffle of 1 to 1000 (the step
    /// 7919 shares no factor with 1000), so the bot's order, up and down are three different orders to tell apart.
    /// </summary>
    public static string Orders(int row) => (row * 7919 % 1000 + 1).ToString(System.Globalization.CultureInfo.InvariantCulture);

    public static string Region(int row) => (row % 4) switch
    {
        0 => "North",
        1 => "South",
        2 => "East",
        _ => "West",
    };

    #endregion
}
