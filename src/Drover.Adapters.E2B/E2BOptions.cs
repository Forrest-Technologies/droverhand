namespace Drover.Adapters.E2B;

/// <summary>The operator's E2B account. The key is configuration held in memory, never a vault secret or a response.</summary>
public sealed class E2BOptions
{
    #region Constants

    /// <summary>The small desktop template that <c>scripts/e2b-build-desktop-template.py</c> builds.</summary>
    public const string SmallDesktopTemplate = "drover-desktop";

    /// <summary>E2B's public desktop template: 8 vCPU and 8 GB. Used only when the operator names it.</summary>
    public const string LargeDesktopTemplate = "desktop";

    #endregion

    #region Properties

    /// <summary>The team API key. E2B keys start with <c>e2b_</c>.</summary>
    public string ApiKey { get; set; } = string.Empty;

    /// <summary>The control plane is <c>api.{Domain}</c> and each sandbox's daemon is <c>49983-{id}.{Domain}</c>.</summary>
    public string Domain { get; set; } = "e2b.app";

    /// <summary>The template a sandbox starts from when the spec names none.</summary>
    public string Template { get; set; } = "base";

    /// <summary>
    /// The template a sandbox with a screen starts from. The default, <see cref="SmallDesktopTemplate"/>, is E2B's public
    /// <c>desktop</c> image (Xvfb, an Xfce session, xdotool, scrot) rebuilt in the operator's account at 2 vCPU and 2 GB by
    /// <c>scripts/e2b-build-desktop-template.py</c>. Set <see cref="LargeDesktopTemplate"/> to opt into the 8 vCPU, 8 GB
    /// machine, which costs about four times as much for every second it runs.
    /// </summary>
    public string DesktopTemplate { get; set; } = SmallDesktopTemplate;

    #endregion

    #region Public Methods

    /// <summary>Whether the text has the shape of an E2B key. E2B refuses any other as malformed.</summary>
    public static bool IsWellFormedKey(string key) => key.StartsWith("e2b_", StringComparison.Ordinal) && key.Length > 4;

    #endregion
}
