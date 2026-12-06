namespace Drover.Engine.Sandboxes;

/// <summary>
/// Whether this server has a sandbox provider, and what it can do. A server without one has no sandbox tools, and the
/// bot editor and the status page say so. Nothing here names the provider or holds its key.
/// </summary>
public sealed class SandboxAvailability(IEnumerable<ISandboxProvider> providers)
{
    #region Properties

    public bool IsConfigured => Capabilities is not null;

    /// <summary>What the server's provider can do, or null when the server has none.</summary>
    public SandboxCapabilities? Capabilities { get; } = providers.SingleOrDefault()?.Capabilities;

    /// <summary>
    /// Whether the provider can give a sandbox a screen. A server with no provider has nothing to narrow, so this is
    /// true there and <see cref="IsConfigured"/> says there are no sandboxes at all.
    /// </summary>
    public bool OffersDesktop => Capabilities?.Desktop ?? true;

    /// <summary>Whether pausing a sandbox keeps its running programs. True on a server with no provider.</summary>
    public bool PauseKeepsProcesses => Capabilities?.PauseKeepsProcesses ?? true;

    #endregion

    #region Public Methods

    /// <summary>
    /// Whether the provider can enforce a network setting. True on a server with no provider, for the same reason as
    /// <see cref="OffersDesktop"/>.
    /// </summary>
    public bool OffersNetwork(NetworkAccess access) => Capabilities?.Networks.Contains(access) ?? true;

    #endregion
}
