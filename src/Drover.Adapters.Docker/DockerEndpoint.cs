namespace Drover.Adapters.Docker;

/// <summary>Where the engine is: a Unix socket path, or a host and port.</summary>
internal sealed record DockerEndpoint(Uri BaseAddress, string? SocketPath)
{
    #region Public Methods

    public string Host => BaseAddress.Host;

    public int Port => BaseAddress.Port;

    /// <summary>
    /// Reads <c>unix:///path</c>, <c>tcp://host:port</c> or <c>http://host:port</c>. Anything else is a setting the
    /// operator must correct, so it says which and never what was typed.
    /// </summary>
    public static DockerEndpoint Parse(string text)
    {
        if (!Uri.TryCreate(text?.Trim(), UriKind.Absolute, out var uri))
        {
            throw Invalid();
        }

        return uri.Scheme switch
        {
            "unix" when uri.AbsolutePath.Length > 1 => new DockerEndpoint(new Uri("http://docker.local/"), uri.AbsolutePath),
            "tcp" or "http" when uri.Port > 0 && uri.Host.Length > 0 =>
                new DockerEndpoint(new Uri($"http://{uri.Host}:{uri.Port}/"), null),
            _ => throw Invalid(),
        };
    }

    #endregion

    #region Private Methods

    private static InvalidOperationException Invalid() =>
        new("The Docker endpoint must look like tcp://docker-proxy:2375 or unix:///var/run/docker.sock.");

    #endregion
}
