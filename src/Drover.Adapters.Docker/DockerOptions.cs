namespace Drover.Adapters.Docker;

/// <summary>
/// The operator's Docker engine and what each sandbox container gets. Nothing here is a secret: the endpoint is an
/// address, and the engine is reached through the socket proxy service, never with a credential.
/// </summary>
public sealed class DockerOptions
{
    #region Properties

    /// <summary><c>unix:///path/to/docker.sock</c> or <c>tcp://host:port</c>. No default: <c>compose.yaml</c> sets it.</summary>
    public string Endpoint { get; set; } = string.Empty;

    /// <summary>The base image, already on the host. The adapter never pulls an image.</summary>
    public string Image { get; set; } = "drover-sandbox:local";

    /// <summary>A stronger container runtime the host has, for example <c>runsc</c>. Empty uses the engine's default.</summary>
    public string Runtime { get; set; } = string.Empty;

    public int MemoryMb { get; set; } = 2048;

    public double Cpus { get; set; } = 2;

    public int PidsLimit { get; set; } = 1024;

    #endregion

    #region Public Methods

    /// <summary>Stops the server at start, naming the setting, when the engine address cannot be read or a limit makes no sense.</summary>
    public void Validate()
    {
        _ = DockerEndpoint.Parse(Endpoint);

        if (string.IsNullOrWhiteSpace(Image))
        {
            throw new InvalidOperationException("Drover:Sandbox:Docker:Image must name the sandbox image.");
        }

        if (MemoryMb < 64 || Cpus <= 0 || PidsLimit < 16)
        {
            throw new InvalidOperationException(
                "Drover:Sandbox:Docker:MemoryMb, Cpus and PidsLimit must be at least 64, above 0 and at least 16.");
        }
    }

    #endregion
}
