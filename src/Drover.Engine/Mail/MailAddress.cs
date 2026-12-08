namespace Drover.Engine.Mail;

/// <summary>
/// A routine's email address and the senders allowed to write to it. The local part is the secret: the server makes it
/// at random, shows it once, and keeps only its hash. The domain is the server's, from the mailbox settings. Nothing
/// here writes the plain local part to a database, a log, or a response except the one response that makes it.
/// </summary>
/// <remarks>
/// The sender rule trusts the <c>From</c> value the adapter supplies. It does not prove that value: an adapter must
/// supply an authenticated or envelope address, not one a message can set for display. The in-memory fake used by the
/// tests cannot prove that, so the rule is only as strong as the adapter behind <see cref="IInboundMail"/>.
/// </remarks>
public static class MailAddress
{
    #region Constants

    /// <summary>The most senders or domains one routine may list.</summary>
    public const int MaxListedSenders = 100;

    /// <summary>The longest one listed sender or domain may be.</summary>
    public const int MaxSenderLength = 320;

    /// <summary>The entropy of a new local part. 24 bytes is about 32 characters of base64url.</summary>
    private const int LocalPartBytes = 24;

    #endregion

    #region Public Methods

    /// <summary>A new local part, unguessable and safe in a URL and an address.</summary>
    public static string NewLocalPart() => Base64Url.EncodeToString(RandomNumberGenerator.GetBytes(LocalPartBytes));

    /// <summary>The whole address, as a person copies it.</summary>
    public static string Full(string localPart, string domain) => $"{localPart}@{domain}";

    /// <summary>The hex SHA-256 of a local part, as <c>sys.find_email_routine</c> takes it and the routine stores it.</summary>
    public static string Hash(string localPart) => Convert.ToHexStringLower(HashBytes(localPart));

    /// <summary>The SHA-256 of a local part, as the routine's column stores it.</summary>
    public static byte[] HashBytes(string localPart) => SHA256.HashData(Encoding.UTF8.GetBytes(Normalize(localPart)));

    /// <summary>Whether a stored hash is the one a found address has, compared in constant time.</summary>
    public static bool Matches(byte[]? stored, byte[] presented) =>
        stored is { Length: not 0 } && CryptographicOperations.FixedTimeEquals(stored, presented);

    /// <summary>The address's local part, or null when the text is not one bare address.</summary>
    public static string? LocalPartOf(string? address) => Parts(address) is { } parts ? parts.LocalPart : null;

    /// <summary>The address's domain, lower case, or null when the text is not one bare address.</summary>
    public static string? DomainOf(string? address) => Parts(address) is { } parts ? parts.Domain : null;

    /// <summary>
    /// Whether a sender is one the routine lists. An entry with an <c>@</c> and something before it is one address; a
    /// leading <c>@</c>, or an entry without one, is a domain. The two sides are compared lower case. A sender that is
    /// not one bare address matches nothing, so a list of <c>example.test</c> cannot be reached by a field that names
    /// two addresses or one address and a domain.
    /// </summary>
    public static bool Allows(IReadOnlyList<string> senders, string from)
    {
        if (Parts(from) is not { } sender)
        {
            return false;
        }

        var address = $"{sender.LocalPart}@{sender.Domain}";
        var domain = sender.Domain;

        foreach (var entry in senders)
        {
            var listed = Normalize(entry);

            if (listed.StartsWith('@'))
            {
                if (string.Equals(listed[1..], domain, StringComparison.Ordinal))
                {
                    return true;
                }

                continue;
            }

            if (listed.Contains('@'))
            {
                if (string.Equals(listed, address, StringComparison.Ordinal))
                {
                    return true;
                }

                continue;
            }

            if (listed.Length > 0 && string.Equals(listed, domain, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>The sentence a save refuses a sender list with, or null when the list is usable.</summary>
    public static string? ValidateSenders(IReadOnlyList<string> senders)
    {
        if (senders.Count > MaxListedSenders)
        {
            return $"List up to {MaxListedSenders} senders or domains.";
        }

        foreach (var entry in senders)
        {
            var listed = entry?.Trim() ?? string.Empty;

            if (listed.Length is 0 or > MaxSenderLength || !IsAddressOrDomain(listed))
            {
                return "List each sender as an address, such as person@example.com, or a domain, such as example.com.";
            }
        }

        return null;
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// One bare address, split at its single <c>@</c>, or null. Whitespace, a second <c>@</c>, a comma, angle brackets,
    /// quotes, and control characters all mean the text is not one address, so a display name carrying a second address
    /// can never pass a list.
    /// </summary>
    private static (string LocalPart, string Domain)? Parts(string? address)
    {
        var text = address?.Trim();

        if (string.IsNullOrEmpty(text) || text.Length > MaxSenderLength)
        {
            return null;
        }

        foreach (var character in text)
        {
            if (char.IsWhiteSpace(character) || char.IsControl(character) || character is ',' or '<' or '>' or '"' or '\'')
            {
                return null;
            }
        }

        var at = text.IndexOf('@');

        if (at <= 0 || at != text.LastIndexOf('@') || at == text.Length - 1)
        {
            return null;
        }

        var localPart = text[..at];
        var domain = text[(at + 1)..];

        return domain.Contains('.') && !domain.StartsWith('.') && !domain.EndsWith('.')
            ? (Normalize(localPart), Normalize(domain))
            : null;
    }

    private static bool IsAddressOrDomain(string listed)
    {
        if (listed.StartsWith('@'))
        {
            return Parts($"x{listed}") is not null;
        }

        return listed.Contains('@') ? Parts(listed) is not null : Parts($"x@{listed}") is not null;
    }

    private static string Normalize(string text) => text.Trim().ToLowerInvariant();

    #endregion
}
