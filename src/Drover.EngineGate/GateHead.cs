namespace Drover.EngineGate;

/// <summary>
/// One request head, read strictly. Anything that could be read two ways (a header line folded, a space before the
/// colon, a bare line feed, a NUL, two Content-Length lines, both Content-Length and Transfer-Encoding) is not a head:
/// <see cref="Parse"/> returns null and the gate answers 403.
/// </summary>
internal sealed class GateHead
{
    #region Private Fields

    private const int MaxHeaders = 64;

    private readonly List<(string Name, string Value)> headers = [];

    #endregion

    #region Constants

    public const int MaxBytes = 16 * 1024;

    #endregion

    #region Properties

    public string Method { get; private init; } = string.Empty;

    /// <summary>The target as sent: a path, then a query string if there is one.</summary>
    public string Target { get; private init; } = string.Empty;

    public string Path => Target.Contains('?', StringComparison.Ordinal) ? Target[..Target.IndexOf('?', StringComparison.Ordinal)] : Target;

    public string Query => Target.Contains('?', StringComparison.Ordinal) ? Target[(Target.IndexOf('?', StringComparison.Ordinal) + 1)..] : string.Empty;

    public IReadOnlyList<(string Name, string Value)> Headers => headers;

    /// <summary>The body's length, 0 when there is no Content-Length line.</summary>
    public long ContentLength { get; private set; }

    public bool HasTransferEncoding => headers.Any(header => header.Name.Equals("Transfer-Encoding", StringComparison.OrdinalIgnoreCase));

    #endregion

    #region Public Methods

    /// <summary>The head from the bytes up to and including the blank line, or null.</summary>
    public static GateHead? Parse(ReadOnlySpan<byte> bytes)
    {
        if (bytes.IndexOfAny((byte)0, (byte)0x7f) >= 0)
        {
            return null;
        }

        var text = Encoding.Latin1.GetString(bytes);

        if (!text.EndsWith("\r\n\r\n", StringComparison.Ordinal) || text.Replace("\r\n", string.Empty, StringComparison.Ordinal).AsSpan().IndexOfAny('\r', '\n') >= 0)
        {
            return null;
        }

        var lines = text[..^4].Split("\r\n");
        var request = lines[0].Split(' ');

        if (request.Length != 3
            || request[0].Length == 0
            || !request[0].All(char.IsAsciiLetterUpper)
            || !request[1].StartsWith('/')
            || request[1].Any(character => character <= ' ')
            || request[2] is not ("HTTP/1.1" or "HTTP/1.0")
            || lines.Length - 1 > MaxHeaders)
        {
            return null;
        }

        var head = new GateHead { Method = request[0], Target = request[1] };

        foreach (var line in lines.Skip(1))
        {
            var colon = line.IndexOf(':', StringComparison.Ordinal);

            if (colon <= 0 || line[0] is ' ' or '\t' || line[colon - 1] is ' ' or '\t' || !line[..colon].All(IsTokenCharacter))
            {
                return null;
            }

            head.headers.Add((line[..colon], line[(colon + 1)..].Trim(' ', '\t')));
        }

        return head.ReadLength() ? head : null;
    }

    public string? Header(string name) =>
        headers.FirstOrDefault(header => header.Name.Equals(name, StringComparison.OrdinalIgnoreCase)).Value;

    /// <summary>
    /// The head to send on: the same request line and headers, minus the ones that describe this connection, with
    /// <c>Connection: close</c> so the engine side holds nothing open for a second request. An upgrade keeps its own.
    /// </summary>
    public byte[] Forwarded(bool upgrade)
    {
        var text = new StringBuilder().Append(Method).Append(' ').Append(Target).Append(" HTTP/1.1\r\n");

        foreach (var (name, value) in headers)
        {
            if (!ConnectionHeader(name, upgrade))
            {
                text.Append(name).Append(": ").Append(value).Append("\r\n");
            }
        }

        text.Append(upgrade ? "Connection: Upgrade\r\nUpgrade: tcp\r\n\r\n" : "Connection: close\r\n\r\n");

        return Encoding.Latin1.GetBytes(text.ToString());
    }

    #endregion

    #region Private Methods

    private static bool IsTokenCharacter(char character) =>
        char.IsAsciiLetterOrDigit(character) || character is '-' or '_' or '.';

    private static bool ConnectionHeader(string name, bool upgrade) =>
        name.Equals("Connection", StringComparison.OrdinalIgnoreCase)
        || name.Equals("Keep-Alive", StringComparison.OrdinalIgnoreCase)
        || name.StartsWith("Proxy-", StringComparison.OrdinalIgnoreCase)
        || name.Equals("TE", StringComparison.OrdinalIgnoreCase)
        || name.Equals("Trailer", StringComparison.OrdinalIgnoreCase)
        || name.Equals("Expect", StringComparison.OrdinalIgnoreCase)
        || (name.Equals("Upgrade", StringComparison.OrdinalIgnoreCase) && upgrade);

    private bool ReadLength()
    {
        var lengths = headers.Where(header => header.Name.Equals("Content-Length", StringComparison.OrdinalIgnoreCase)).ToList();

        if (lengths.Count > 1 || (lengths.Count == 1 && HasTransferEncoding))
        {
            return false;
        }

        if (lengths.Count == 0)
        {
            return true;
        }

        ContentLength = long.TryParse(lengths[0].Value, NumberStyles.None, CultureInfo.InvariantCulture, out var length) ? length : -1;

        return ContentLength >= 0;
    }

    #endregion
}
