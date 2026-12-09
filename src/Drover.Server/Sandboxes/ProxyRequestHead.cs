namespace Drover.Server.Sandboxes;

/// <summary>
/// The first line and headers of a request to the egress proxy, parsed as far as the proxy needs and no further. The
/// proxy reads the head to decide; it never reads or keeps a path, a query, a header value or a body beyond that, and
/// logs none of them.
/// </summary>
internal sealed class ProxyRequestHead
{
    #region Private Fields

    private static readonly HashSet<string> hopByHop = new(
        ["Proxy-Authorization", "Proxy-Connection", "Proxy-Authenticate", "Connection", "Keep-Alive"],
        StringComparer.OrdinalIgnoreCase);

    #endregion

    #region Constants

    /// <summary>The largest head the proxy reads. A fixed parser bound, not a limit of any rule.</summary>
    public const int MaxBytes = 64 * 1024;

    #endregion

    #region Properties

    public required string Method { get; init; }

    /// <summary>The request target as sent: <c>host:port</c> for CONNECT, an absolute URI for a plain request.</summary>
    public required string Target { get; init; }

    public required string Version { get; init; }

    /// <summary>Header lines, name and value, in the order sent.</summary>
    public required IReadOnlyList<(string Name, string Value)> Headers { get; init; }

    #endregion

    #region Public Methods

    /// <summary>Parses the head, which ends before its blank line. Null when it is not a request line and headers.</summary>
    public static ProxyRequestHead? Parse(string text)
    {
        var lines = text.Split("\r\n");

        if (lines.Any(line => line.AsSpan().ContainsAny('\r', '\n', '\0')))
        {
            return null;
        }

        var first = lines[0].Split(' ');

        if (first.Length != 3 || first[0].Length == 0 || !first[0].All(char.IsAsciiLetter) || first[1].Length == 0 || !first[2].StartsWith("HTTP/1.", StringComparison.Ordinal))
        {
            return null;
        }

        List<(string Name, string Value)> headers = [];

        foreach (var line in lines.Skip(1))
        {
            var colon = line.IndexOf(':', StringComparison.Ordinal);

            if (colon < 1)
            {
                return null;
            }

            headers.Add((line[..colon].Trim(), line[(colon + 1)..].Trim()));
        }

        return new ProxyRequestHead { Method = first[0], Target = first[1], Version = first[2], Headers = headers };
    }

    public string? Header(string name) =>
        Headers.Where(header => header.Name.Equals(name, StringComparison.OrdinalIgnoreCase)).Select(header => header.Value).FirstOrDefault();

    /// <summary>The sandbox id and token of a Basic proxy authorization, or null when it is missing or not of that shape.</summary>
    public (Guid SandboxId, string Token)? Credentials()
    {
        if (Header("Proxy-Authorization") is not { } value || !value.StartsWith("Basic ", StringComparison.OrdinalIgnoreCase))
        {
            return null;
        }

        try
        {
            var decoded = Encoding.UTF8.GetString(Convert.FromBase64String(value[6..].Trim()));
            var colon = decoded.IndexOf(':', StringComparison.Ordinal);

            return colon > 4
                && decoded.StartsWith("sbx-", StringComparison.Ordinal)
                && Guid.TryParse(decoded.AsSpan(4, colon - 4), out var id)
                    ? (id, decoded[(colon + 1)..])
                    : null;
        }
#pragma warning disable DRV0005
        catch (FormatException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    /// <summary>
    /// The host and port a request names: from <c>host:port</c> for CONNECT, or from an <c>http://</c> address for a
    /// plain request. Null for anything else, including an origin-form request, a request for another scheme, and one
    /// with a user name in its address.
    /// </summary>
    public (string Host, int Port)? Destination()
    {
        if (Method.Equals("CONNECT", StringComparison.Ordinal))
        {
            return Uri.TryCreate($"tcp://{Target}", UriKind.Absolute, out var authority)
                && Target.Contains(':', StringComparison.Ordinal)
                && authority.Port > 0
                && authority.UserInfo.Length == 0
                && authority.PathAndQuery == "/"
                && ValidHost(authority.IdnHost)
                    ? (authority.IdnHost.Trim('[', ']').ToLowerInvariant(), authority.Port)
                    : null;
        }

        return Uri.TryCreate(Target, UriKind.Absolute, out var uri)
            && uri.Scheme == Uri.UriSchemeHttp
            && uri.UserInfo.Length == 0
            && ValidHost(uri.IdnHost)
                ? (uri.IdnHost.Trim('[', ']').ToLowerInvariant(), uri.Port)
                : null;
    }

    /// <summary>The request line and headers for the server the proxy forwards to: origin-form, without the proxy's own headers.</summary>
    public byte[] ForwardedHead()
    {
        var uri = new Uri(Target);
        StringBuilder text = new();
        text.Append(Method).Append(' ').Append(uri.PathAndQuery).Append(" HTTP/1.1\r\n");

        foreach (var (name, value) in Headers)
        {
            if (!hopByHop.Contains(name))
            {
                text.Append(name).Append(": ").Append(value).Append("\r\n");
            }
        }

        if (Header("Host") is null)
        {
            text.Append("Host: ").Append(uri.Authority).Append("\r\n");
        }

        text.Append("Connection: close\r\n\r\n");

        return Encoding.ASCII.GetBytes(text.ToString());
    }

    #endregion

    #region Private Methods

    /// <summary>A name made of letters, digits, dots and hyphens, or an address literal: nothing that could end a log line or smuggle a path.</summary>
    private static bool ValidHost(string host)
    {
        var bare = host.Trim('[', ']');

        return bare.Length is > 0 and <= 253
            && (IPAddress.TryParse(bare, out _) || bare.All(character => char.IsAsciiLetterOrDigit(character) || character is '.' or '-' or '_'));
    }

    #endregion
}
