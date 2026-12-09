namespace Drover.Domain.Sandboxes;

/// <summary>One of the built-in sandbox sizes. The list is fixed in code: these are the choices most people need.</summary>
public sealed record SandboxSize(string Name, string Label, int Cpu, int MemoryMb);

/// <summary>
/// The three built-in sizes a bot's sandbox can have, and the name of the fourth, <see cref="Custom"/>, where a person
/// types the cores and the memory. Not configuration: an operator tightens what is offered with
/// <see cref="Policy.DeploymentPolicy.MaxSandboxCpu"/> and <see cref="Policy.DeploymentPolicy.MaxSandboxMemoryMb"/>.
/// </summary>
public static class SandboxSizes
{
    #region Constants

    /// <summary>The name that means the bot's own cores and memory (<c>SandboxSettings.Cpu</c> and <c>MemoryMb</c>).</summary>
    public const string Custom = "custom";

    public const int LeastCustomCpu = 1;

    public const int LeastCustomMemoryMb = 256;

    private const int MegabytesInGigabyte = 1024;

    #endregion

    #region Properties

    public static IReadOnlyList<SandboxSize> Named { get; } =
    [
        new("small", "Small", 1, 1024),
        new("standard", "Standard", 2, 2048),
        new("large", "Large", 4, 8192),
    ];

    #endregion

    #region Public Methods

    public static SandboxSize? Find(string? name) =>
        Named.FirstOrDefault(size => string.Equals(size.Name, name, StringComparison.Ordinal));

    /// <summary>The label a person reads, with only what the provider can set: "Small (1 core, 1 GB)" or "Small (1 core)".</summary>
    public static string LabelFor(SandboxSize size, SandboxCapabilities capabilities)
    {
        List<string> parts = [];

        if (capabilities.CpuAtCreate)
        {
            parts.Add(size.Cpu == 1 ? "1 core" : $"{size.Cpu} cores");
        }

        if (capabilities.MemoryAtCreate)
        {
            parts.Add(size.MemoryMb % MegabytesInGigabyte == 0 ? $"{size.MemoryMb / MegabytesInGigabyte} GB" : $"{size.MemoryMb} MB");
        }

        return $"{size.Label} ({string.Join(", ", parts)})";
    }

    #endregion
}
