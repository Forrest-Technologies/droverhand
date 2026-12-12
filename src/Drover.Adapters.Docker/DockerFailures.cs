namespace Drover.Adapters.Docker;

/// <summary>
/// Turns Docker engine answers into <see cref="SandboxProviderException"/>. Messages are fixed text a person can act
/// on: the engine's own message can name paths and ids, and nothing from a request is ever put in one.
/// </summary>
internal static class DockerFailures
{
    #region Constants

    public const string UnreachableText = "Docker could not be reached. Check that the docker-gate and docker-proxy services are running: docker compose ps.";

    public const string NoSocketText =
        "The Docker socket was not found. If Docker's socket is not at /var/run/docker.sock, set DOCKER_SOCKET in .env and run docker compose up again.";

    public const string NoDesktopImageText = "The desktop sandbox image is not built yet. Run docker compose up --build.";

    public const string NetworkSetupText = "The sandbox's network could not be set up. Try again in a moment.";

    /// <summary>Said on the status page when the adapter cannot offer a network: the server is not inside a container on this engine.</summary>
    public const string NoNetworkText =
        "Docker sandboxes have no network because the server is not running in a container on the same Docker host. Start it with docker compose.";

    /// <summary>
    /// Said when a sandbox with a network is asked for before the adapter has found the server's container, as just after
    /// a start or while the engine does not answer. Not a reason to change the bot's setting.
    /// </summary>
    public const string StartingText = "The sandbox service is still starting, so a sandbox with a network cannot be made yet. Try again in a moment.";

    public const string NoProxyText = "Docker sandboxes have no network because Drover's egress proxy is turned off.";

    public const string NoImageText = "The sandbox image is not built yet. Run docker compose up --build.";

    #endregion

    #region Public Methods

    public static SandboxProviderException Unreachable() => new(SandboxFailure.Unavailable, UnreachableText);

    public static SandboxProviderException NoSocket() => new(SandboxFailure.Unavailable, NoSocketText);

    public static SandboxProviderException NoDesktopImage() => new(SandboxFailure.Rejected, NoDesktopImageText);

    public static SandboxProviderException NoImage() => new(SandboxFailure.Rejected, NoImageText);

    /// <summary>A status the engine, or the proxy in front of it, answered with. <paramref name="message"/> is only read, never repeated.</summary>
    public static SandboxProviderException FromStatus(int status, string? message) =>
        status switch
        {
            404 => new(SandboxFailure.NotFound, "Docker has no such sandbox, file, or folder."),
            409 when IsNotRunning(message) => NotRunning(),
            409 => new(SandboxFailure.Conflict, "The sandbox is changing state. Try again shortly."),
            403 => new(
                SandboxFailure.Forbidden,
                "The docker gate or docker-proxy refused this request. It only allows the calls the sandbox adapter makes."),
            502 or 504 => NoSocket(),
            <= 0 or >= 500 => new(SandboxFailure.Unavailable, "Docker failed on its side. Try again shortly."),
            _ => new(SandboxFailure.Rejected, $"Docker refused the request (HTTP {status})."),
        };

    /// <summary>The network is not known to be there or not yet. The settler tries again within half a minute.</summary>
    public static SandboxProviderException Starting() => new(SandboxFailure.RetryLater, StartingText, TimeSpan.FromSeconds(30));

    public static SandboxProviderException Changing() =>
        new(SandboxFailure.Conflict, "The sandbox is changing state. Try again shortly.");

    public static SandboxProviderException NetworkSetup() => new(SandboxFailure.Unavailable, NetworkSetupText);

    public static SandboxProviderException NotRunning() =>
        new(SandboxFailure.NotRunning, "The sandbox is stopped. Resuming it and trying again can work.");

    public static SandboxProviderException HandleMismatch() =>
        new(SandboxFailure.HandleMismatch, "The sandbox does not belong to this space and group, so nothing was done.");

    public static SandboxProviderException Unauthorized() =>
        new(SandboxFailure.Unauthorized, "The sandbox refused the access token, so nothing was done.");

    public static SandboxProviderException TimedOut() =>
        new(SandboxFailure.TimedOut, "The command was still running at its time limit and was stopped.");

    public static SandboxProviderException Malformed() =>
        new(SandboxFailure.Unavailable, "Docker answered in a form DroverHand does not read.");

    public static SandboxProviderException NotSupported(string what) => new(SandboxFailure.NotSupported, what);

    #endregion

    #region Private Methods

    private static bool IsNotRunning(string? message) =>
        message?.Contains("is not running", StringComparison.OrdinalIgnoreCase) == true
        || message?.Contains("is paused", StringComparison.OrdinalIgnoreCase) == true;

    #endregion
}
