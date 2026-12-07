namespace Drover.Contracts.Appearance;

/// <summary>
/// A theme, mode, accent, and liveness that follow a person's account across devices. The liveness says how a working
/// bot shows it works: the trail, the ticker, the live edge, or one of the combinations of them offered.
/// </summary>
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record AppearanceSetting(string ThemeId, string Mode, string Accent = "theme", string Liveness = "trail-ticker")
{
    #region Private Fields

    public const int MaxThemeIdLength = 40;

    public const int MaxAccentLength = 40;

    public const int MaxLivenessLength = 20;

    #endregion

    #region Properties

    public static IReadOnlyList<string> Modes { get; } = ["system", "dark", "light", "black"];

    public static IReadOnlyList<string> Accents { get; } = ["theme", "orange", "green", "blue"];

    /// <summary>The liveness styles offered, the default first.</summary>
    public static IReadOnlyList<string> Livenesses { get; } = ["trail-ticker", "ticker", "edge-ticker", "trail", "edge", "all"];

    #endregion
}
