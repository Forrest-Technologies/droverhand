namespace Drover.Contracts.Connectors;

/// <summary>
/// What a clipboard's text may be before it goes anywhere a person's secrets must not: a run event, a tool argument, a
/// tool result, the model's context. A password manager puts a password on the clipboard, and a bot that read it would
/// carry it into all of those. The server and the computer both ask here; the computer asks first, so text that looks
/// like a secret never leaves it.
/// </summary>
/// <remarks>
/// A guess and not a proof: it looks for the shapes secrets are known to have (a private key block, the prefix an
/// issuer gives its tokens, a value named like a password, a lone string of mixed characters), and it prefers refusing
/// a harmless text to passing a secret on.
/// </remarks>
public static partial class ClipboardText
{
    #region Constants

    public const string SecretSentence =
        "The clipboard text looks like a secret, such as a password or a key, so it is not passed to or from a bot. Ask the person to paste it themselves.";

    /// <summary>The fewest characters a lone string needs to be taken for a password.</summary>
    private const int MinPasswordCharacters = 10;

    /// <summary>The most characters a lone string may have to be taken for a password; a longer one is prose or data.</summary>
    private const int MaxPasswordCharacters = 128;

    /// <summary>The fewest characters of a lone run of letters and digits to be taken for a generated key.</summary>
    private const int MinKeyCharacters = 32;

    #endregion

    #region Public Methods

    /// <summary>True when the text has the shape of a secret.</summary>
    public static bool LooksSecret(string text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return false;
        }

        return PrivateKey().IsMatch(text)
            || IssuedToken().IsMatch(text)
            || NamedValue().IsMatch(text)
            || LoneString(text.Trim());
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// A single string with no space in it: a password, which has lower case, upper case, a digit and a sign, or a
    /// generated key, which is long and has letters and digits. A link, a path with a drive and a word are none.
    /// </summary>
    private static bool LoneString(string text)
    {
        if (text.Length < MinPasswordCharacters || text.Any(char.IsWhiteSpace) || text.Contains("://", StringComparison.Ordinal))
        {
            return false;
        }

        var lower = text.Any(char.IsLower);
        var upper = text.Any(char.IsUpper);
        var digit = text.Any(char.IsDigit);
        var sign = text.Any(character => !char.IsLetterOrDigit(character));

        if (text.Length <= MaxPasswordCharacters && lower && upper && digit && sign)
        {
            return true;
        }

        return text.Length >= MinKeyCharacters && KeyShape().IsMatch(text) && digit && (lower || upper);
    }

    [GeneratedRegex(@"-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----", RegexOptions.CultureInvariant)]
    private static partial Regex PrivateKey();

    [GeneratedRegex(
        @"(?<![A-Za-z0-9])(sk-[A-Za-z0-9_-]{16,}|sk_(live|test)_[A-Za-z0-9]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|xox[abprs]-[A-Za-z0-9-]{10,}|(AKIA|ASIA)[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|npm_[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})",
        RegexOptions.CultureInvariant)]
    private static partial Regex IssuedToken();

    /// <summary>A value given a name that says it is secret: <c>password: x</c>, <c>API_KEY=x</c>, <c>Authorization: Bearer x</c>.</summary>
    [GeneratedRegex(
        @"\b(password|passwd|pwd|passphrase|secret|token|api[_ -]?key|apikey|access[_ -]?key|private[_ -]?key|client[_ -]?secret|authorization|bearer)\b""?\s*[:=]\s*""?\S{6,}|\bbearer\s+[A-Za-z0-9._~+/=-]{16,}",
        RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex NamedValue();

    [GeneratedRegex(@"^[A-Za-z0-9+/_=-]+$", RegexOptions.CultureInvariant)]
    private static partial Regex KeyShape();

    #endregion
}
