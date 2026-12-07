namespace Drover.Ui.Theme;

/// <summary>
/// How a working bot shows that it works, as a person chose it: which of the three pieces stand at the live edge of a
/// conversation. The trail lays one tick for each step of the run, the ticker says what the bot is doing in words, and
/// the live edge is a mark where the answer grows. Only the combinations listed here are offered, each one click.
/// </summary>
public sealed record LivenessStyle(string Id, string Name, string Detail, bool Trail, bool Ticker, bool Edge)
{
    #region Private Fields

    public const string DefaultId = "trail-ticker";

    #endregion

    #region Properties

    /// <summary>The styles offered, the default first. Their ids are the ones the account keeps.</summary>
    public static IReadOnlyList<LivenessStyle> All { get; } =
    [
        new(DefaultId, "Trail and ticker", "A tick for each step, and what the bot is doing in words.", true, true, false),
        new("ticker", "Ticker", "What the bot is doing, in words.", false, true, false),
        new("edge-ticker", "Live edge and ticker", "A mark where the answer grows, and what the bot is doing in words.", false, true, true),
        new("trail", "Trail", "A tick for each step.", true, false, false),
        new("edge", "Live edge", "A mark where the answer grows.", false, false, true),
        new("all", "All three", "The trail, the ticker, and the live edge together.", true, true, true),
    ];

    public static LivenessStyle Default => All[0];

    #endregion

    #region Public Methods

    /// <summary>The style an id names, or the default for one this version does not know.</summary>
    public static LivenessStyle Of(string? id) => All.FirstOrDefault(style => style.Id == id) ?? Default;

    #endregion
}
