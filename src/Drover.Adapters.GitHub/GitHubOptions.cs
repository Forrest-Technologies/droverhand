namespace Drover.Adapters.GitHub;

/// <summary>
/// The operator's GitHub App, under <c>Drover:Git:GitHub</c>. The private key is server configuration held in memory
/// only: it signs the app's requests for short-lived installation tokens and is never written to the database, the
/// vault, a log, or an answer. Every address is here so a GitHub Enterprise Server can be named instead.
/// </summary>
public sealed class GitHubOptions
{
    #region Private Fields

    public const string Section = "Drover:Git:GitHub";

    public const string UserAgent = "DroverHand";

    #endregion

    #region Properties

    /// <summary>The app's client id. It names the app in device sign-in and in the app's signed requests.</summary>
    public string ClientId { get; set; } = string.Empty;

    /// <summary>The app's client secret. Optional: with it, a person's sign-in token is revoked as soon as it was used.</summary>
    public string ClientSecret { get; set; } = string.Empty;

    /// <summary>The app's private key, PEM. Set from <c>PrivateKey</c> or the file named by <c>PrivateKeyFile</c>.</summary>
    public string PrivateKey { get; set; } = string.Empty;

    /// <summary>The app's name in its public address, for the page where a person adds it to another account.</summary>
    public string AppSlug { get; set; } = string.Empty;

    public Uri WebAddress { get; set; } = new("https://github.com/");

    public Uri ApiAddress { get; set; } = new("https://api.github.com/");

    /// <summary>The host git talks to.</summary>
    public string GitHost { get; set; } = "github.com";

    #endregion
}
