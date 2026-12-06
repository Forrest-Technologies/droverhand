namespace Drover.Presentation.ViewModels;

/// <summary>
/// The approval levels as a person reads them: a name, and one sentence that says exactly what the level does. The
/// server keeps the levels' words; these are only how they read.
/// </summary>
public static class ApprovalWords
{
    #region Constants

    public const string Writes = "writes";

    public const string Purchases = "purchases";

    public const string Never = "never";

    /// <summary>A bot that follows its space's level.</summary>
    public const string FollowSpace = "space";

    #endregion

    #region Properties

    /// <summary>Every level, strictest first.</summary>
    public static IReadOnlyList<string> All { get; } = [Writes, Purchases, Never];

    #endregion

    #region Public Methods

    public static string Title(string level) => level switch
    {
        Purchases => "Ask only before purchases and computers",
        Never => "Never ask",
        _ => "Ask before anything that writes",
    };

    public static string About(string level) => level switch
    {
        Purchases =>
            "A tool set to Ask runs without asking, unless it spends money, such as placing a phone call, or uses the bot's computer.",
        Never =>
            "A tool set to Ask runs without asking. Rules that block or ask still apply, and making a bot, taking over a screen and typing a secret always ask.",
        _ => "A tool set to Ask never runs without a person's approval. Tools that change something start at Ask.",
    };

    /// <summary>The sentence for a level this server does not let bots go past.</summary>
    public static string ServerFloor(string loosest) => $"This server does not let bots ask less than \"{Title(loosest)}\".";

    #endregion
}
