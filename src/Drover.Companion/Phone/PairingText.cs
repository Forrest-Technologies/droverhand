namespace Drover.Companion.Phone;

/// <summary>
/// Reads what the person pasted or typed to pair this phone: the command "Add a computer" shows
/// (<c>drover-connector https://drover.example ABCD-EFGH-JKLM</c>), or an address and a code on their own. It finds
/// the two and checks their shape; the server decides whether the code is good.
/// </summary>
public static class PairingText
{
    #region Constants

    public const string NoAddressSentence = "Enter your server's address. It looks like https://drover.example.";

    public const string NoCodeSentence = "Enter the code that Add a computer shows in DroverHand. It looks like ABCD-EFGH-JKLM.";

    private const int CodeGroups = 3;

    private const int GroupCharacters = 4;

    #endregion

    #region Public Methods

    /// <summary>The address and the code in <paramref name="pasted"/>, each null when it holds none.</summary>
    public static PairingRead Find(string? pasted)
    {
        var words = (pasted ?? string.Empty).Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);

        return new PairingRead(
            words.FirstOrDefault(word => word.Contains("://", StringComparison.Ordinal)),
            words.Where(IsCode).Select(word => word.ToUpperInvariant()).FirstOrDefault());
    }

    /// <summary>
    /// The server and the code to pair with, or the sentence that says what is missing or wrong. The address must be
    /// one <see cref="ConnectorHttp.Check"/> takes: HTTPS, or plain HTTP to this device itself.
    /// </summary>
    public static (Uri? Origin, string? Code, string? Refusal) Check(string? address, string? code)
    {
        if (string.IsNullOrWhiteSpace(address))
        {
            return (null, null, NoAddressSentence);
        }

        var (origin, refusal) = ConnectorHttp.Check(address);

        if (origin is null)
        {
            return (null, null, refusal ?? NoAddressSentence);
        }

        return Find(code).Code is { } found ? (origin, found, null) : (null, null, NoCodeSentence);
    }

    #endregion

    #region Private Methods

    /// <summary>Three groups of four letters or digits with a dash between them.</summary>
    private static bool IsCode(string word)
    {
        var groups = word.Split('-');
        return groups.Length == CodeGroups
            && groups.All(group => group.Length == GroupCharacters && group.All(char.IsAsciiLetterOrDigit));
    }

    #endregion
}


/// <summary>What a pasted text held: a server's address and a pairing code, either of them null when it had none.</summary>
public sealed record PairingRead(string? Address, string? Code);
