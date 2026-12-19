namespace Drover.Domain.Push;

/// <summary>What this server accepts as an Expo push token, and nothing else.</summary>
public static class ExpoPushTokens
{
    #region Constants

    public const int MaxLength = 256;

    public const int MaxTicketLength = 128;

    #endregion

    #region Public Methods

    /// <summary>
    /// An Expo token is <c>ExponentPushToken[…]</c> or <c>ExpoPushToken[…]</c>, with a bounded inner value of letters,
    /// digits, underscore, and hyphen. Anything else is refused before it is stored or sent.
    /// </summary>
    public static bool IsWellFormed(string? token)
    {
        if (token is not { Length: > 0 and <= MaxLength })
        {
            return false;
        }

        return HasWrappedValue(token, "ExponentPushToken[") || HasWrappedValue(token, "ExpoPushToken[");
    }

    public static bool IsTicketId(string? ticketId) =>
        ticketId is { Length: > 0 and <= MaxTicketLength }
        && ticketId.All(character => char.IsAsciiLetterOrDigit(character) || character is '-' or '_');

    #endregion

    #region Private Methods

    private static bool HasWrappedValue(string token, string prefix)
    {
        if (!token.StartsWith(prefix, StringComparison.Ordinal) || !token.EndsWith(']'))
        {
            return false;
        }

        var inner = token.AsSpan(prefix.Length, token.Length - prefix.Length - 1);
        if (inner.Length == 0)
        {
            return false;
        }

        foreach (var character in inner)
        {
            if (!char.IsAsciiLetterOrDigit(character) && character is not '_' and not '-')
            {
                return false;
            }
        }

        return true;
    }

    #endregion
}
