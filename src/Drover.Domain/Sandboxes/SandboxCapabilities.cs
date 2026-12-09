namespace Drover.Domain.Sandboxes;

/// <summary>
/// What one sandbox provider can do. Fixed while the server runs. The engine reads it before it offers a setting,
/// a tool or a control, so nothing is promised that the provider would refuse at first use.
/// </summary>
public sealed record SandboxCapabilities
{
    #region Properties

    /// <summary>A spec with <see cref="SandboxSpec.Desktop"/> gives a machine with a display the desktop scripts can drive.</summary>
    public required bool Desktop { get; init; }

    /// <summary>The network settings the provider can enforce. Always holds <see cref="NetworkAccess.Off"/>.</summary>
    public required IReadOnlySet<NetworkAccess> Networks { get; init; }

    /// <summary>Programs running in a sandbox are still running after pause and resume. When false, only files are kept.</summary>
    public required bool PauseKeepsProcesses { get; init; }

    /// <summary>The provider pauses a sandbox by itself when its idle time runs out. When false, Drover's sweep pauses it.</summary>
    public required bool PausesOnItsOwn { get; init; }

    /// <summary>
    /// Each sandbox is its own virtual machine or stronger. A provider without this is not registered where the
    /// deployment allows hard boundaries only.
    /// </summary>
    public required bool HardBoundary { get; init; }

    /// <summary>A spec with <see cref="SandboxSpec.Cpu"/> gives a sandbox with that many cores. Defaults to false.</summary>
    public bool CpuAtCreate { get; init; }

    /// <summary>A spec with <see cref="SandboxSpec.MemoryMb"/> gives a sandbox with that much memory. Defaults to false.</summary>
    public bool MemoryAtCreate { get; init; }

    #endregion
}
