namespace Drover.Connector;

/// <summary>
/// The connector's one HTTP client. It talks to one Drover server only, over HTTPS, or plain HTTP to this computer's
/// own loopback address for a server run on the same machine. There is no option to skip certificate checks.
/// </summary>
public static class ConnectorHttp
{
    #region Constants

    public const string NotSecureSentence =
        "The server address must start with https://. Plain http:// works only for a server on this computer.";

    #endregion

    #region Public Methods

    /// <summary>The origin as the connector keeps it, or the sentence that says why it cannot be used.</summary>
    public static (Uri? Origin, string? Refusal) Check(string address)
    {
        if (!Uri.TryCreate(address.Trim(), UriKind.Absolute, out var parsed)
            || parsed.Scheme is not ("https" or "http")
            || !string.IsNullOrEmpty(parsed.UserInfo))
        {
            return (null, "That is not a server address. It looks like https://drover.example.");
        }

        if (parsed.Scheme == Uri.UriSchemeHttp && !parsed.IsLoopback)
        {
            return (null, NotSecureSentence);
        }

        return (new Uri(parsed.GetLeftPart(UriPartial.Authority)), null);
    }

    /// <summary>A client for <paramref name="origin"/>. Throws when the origin is not one <see cref="Check"/> accepts.</summary>
    public static HttpClient Create(Uri origin) => Create(origin, null);

    #endregion

    #region Internal Methods

    /// <summary>A client over <paramref name="handler"/>, for the in-process server of the tests.</summary>
    internal static HttpClient Create(Uri origin, HttpMessageHandler? handler)
    {
        if (Check(origin.ToString()) is not { Origin: { } checkedOrigin })
        {
            throw new ArgumentException(NotSecureSentence, nameof(origin));
        }

        // The connector on a person's own computer is the one program that builds its own client: it is not the
        // server, so the server's outbound policy (IHttpClientFactory, OutboundHttp) does not apply to it.
#pragma warning disable RS0030
        var client = handler is null
            ? new HttpClient(Handler(useCookies: true))
            : new HttpClient(handler, disposeHandler: false);
#pragma warning restore RS0030
        client.BaseAddress = checkedOrigin;
        client.Timeout = Timeout.InfiniteTimeSpan;
        return client;
    }

    // Only local connector transports use this handler, always against their checked paired origin.
#pragma warning disable RS0030
    internal static SocketsHttpHandler Handler(bool useCookies = false) =>
        new() { AllowAutoRedirect = false, UseCookies = useCookies, PooledConnectionLifetime = TimeSpan.FromMinutes(5) };
#pragma warning restore RS0030

    #endregion
}
