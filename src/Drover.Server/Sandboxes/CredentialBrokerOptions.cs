namespace Drover.Server.Sandboxes;

/// <summary>
/// The egress proxy's own settings, from <c>Drover:SecretBroker</c>. Its limits on connections and bytes are
/// deployment rules, not settings here (<see cref="DeploymentPolicy.MaxBrokerConnectionsPerSandbox"/>).
/// </summary>
public sealed class CredentialBrokerOptions
{
    #region Constants

    public const string Section = "Drover:SecretBroker";

    #endregion

    #region Properties

    /// <summary>
    /// Whether the listener runs. Null leaves it to the sandbox provider: on for Docker, which reaches it over a private
    /// network with no setup, and off for any other provider, whose machines would need a public address and a certificate.
    /// </summary>
    public bool? Listen { get; set; }

    /// <summary>The port the listener binds, on every address of the server's own machine or container.</summary>
    public int Port { get; set; } = 8081;

    /// <summary>A certificate (PEM) for TLS on the listener. Empty serves plain HTTP, which is right on a private network with one other party.</summary>
    public string CertificatePath { get; set; } = string.Empty;

    /// <summary>The certificate's private key (PEM), when it is not in the certificate file.</summary>
    public string CertificateKeyPath { get; set; } = string.Empty;

    /// <summary>How long a connection may sit with no byte moving, in either direction, before it is closed.</summary>
    public int IdleSeconds { get; set; } = 120;

    /// <summary>How long the proxy waits to connect to the host a sandbox asked for.</summary>
    public int ConnectSeconds { get; set; } = 15;

    /// <summary>How many wrong logins one address may send in a minute before it is refused without being checked. A request with no login is asked for one and does not count.</summary>
    public int SignInFailuresPerMinute { get; set; } = 20;

    /// <summary>
    /// The ports a sandbox may ask for, comma separated. Anything else is refused, so the proxy is a way to the web and
    /// not to other services.
    /// </summary>
    public string Ports { get; set; } = "80,443,8080,8443";

    #endregion

    #region Public Methods

    /// <summary>The ports in <see cref="Ports"/>, or none when the text is not a list of ports.</summary>
    public IReadOnlySet<int> AllowedPorts() =>
        Ports.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(text => int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var port) ? port : 0)
            .ToHashSet();

    public void Validate()
    {
        var ports = AllowedPorts();

        if (Port is < 1 or > 65535 || IdleSeconds < 1 || ConnectSeconds < 1 || SignInFailuresPerMinute < 1 || ports.Count == 0
            || ports.Any(port => port is < 1 or > 65535))
        {
            throw new InvalidOperationException(
                $"{Section}: Port and Ports must be between 1 and 65535, and IdleSeconds, ConnectSeconds and SignInFailuresPerMinute at least 1.");
        }
    }

    #endregion
}
