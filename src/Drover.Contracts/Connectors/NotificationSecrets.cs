namespace Drover.Contracts.Connectors;

/// <summary>
/// What a phone notification may say before a bot is sent it. A notification is where a one-time code, a bank's
/// confirmation and a password-reset link arrive, and what a bot is sent goes into a run event and the model's
/// context. The phone asks here first, so such text never leaves it; the server asks again on what it receives.
/// </summary>
/// <remarks>
/// A guess and not a proof, like <see cref="ClipboardText"/>, which it builds on: it prefers hiding a harmless
/// notification to passing a code on. The app and the time are kept by the callers; only the words are replaced.
/// </remarks>
public static partial class NotificationSecrets
{
    #region Constants

    public const string HiddenSentence = "Hidden: it looks like a code or a secret.";

    #endregion

    #region Public Methods

    /// <summary>True when the title or the text has the shape of a secret, a one-time code or a link that signs in or resets.</summary>
    public static bool LooksSecret(string? title, string? text)
    {
        var written = string.Join('\n', new[] { title, text }.Where(part => !string.IsNullOrWhiteSpace(part)));

        return written.Length > 0
            && (ClipboardText.LooksSecret(written)
                || (CodeWording().IsMatch(written) && Code().IsMatch(written))
                || TokenLink().IsMatch(written)
                || SignInLink().IsMatch(written));
    }

    #endregion

    #region Private Methods

    /// <summary>Words a message uses around a code that signs someone in or confirms something.</summary>
    [GeneratedRegex(
        @"\b(code|codes|otp|passcode|pin|verification|verify|one[- ]time|2fa|authentication|authenticate|security|login|log[- ]in|sign[- ]in|password|confirm|confirmation)\b",
        RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex CodeWording();

    /// <summary>A code: four to eight digits on their own, an issuer's letter prefix and dash before them, or two groups of three.</summary>
    [GeneratedRegex(@"(?<![\d])(?:[A-Za-z]{1,3}-)?\d{4,8}(?![\d])|(?<![\d])\d{3}[- ]\d{3}(?![\d])", RegexOptions.CultureInvariant)]
    private static partial Regex Code();

    /// <summary>A link that carries a token, a code or a signature in its query.</summary>
    [GeneratedRegex(@"https?://\S*[?&;](access_token|token|code|otp|key|sig|signature|ticket)=\S{6,}", RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex TokenLink();

    /// <summary>A link that signs in, resets, verifies or invites, ending in a long token of its own.</summary>
    [GeneratedRegex(
        @"https?://\S*(reset|recover|verify|confirm|magic|log-?in|sign-?in|activate|invite|password)\S*/[A-Za-z0-9_-]{20,}",
        RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex SignInLink();

    #endregion
}
