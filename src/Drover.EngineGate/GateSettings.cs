namespace Drover.EngineGate;

/// <summary>What the gate lets a container be made with. Every default is what DroverHand's Docker adapter sends.</summary>
internal sealed class GateSettings
{
    #region Constants

    public const int MaxBodyBytes = 64 * 1024;

    #endregion

    #region Properties

    /// <summary>The images a sandbox may start from: the base image and the desktop image. A name that is not here is refused.</summary>
    public IReadOnlyList<string> Images { get; init; } = ["drover-sandbox:local", "drover-sandbox-desktop:local"];

    /// <summary>The runtime the operator named for sandboxes, or null for the engine's own. Any other is refused.</summary>
    public string? Runtime { get; init; }

    /// <summary>The users a container or an exec may run as. Root is never one of them.</summary>
    public IReadOnlyList<string> Users { get; init; } = ["user"];

    public long MaxMemoryBytes { get; init; } = 32L * 1024 * 1024 * 1024;

    public long MaxNanoCpus { get; init; } = 32L * 1_000_000_000;

    public long MaxPids { get; init; } = 8192;

    /// <summary>The place the sandbox's volume is mounted, and the only mount a container has.</summary>
    public string MountTarget { get; init; } = "/home/user";

    /// <summary>The name the server answers to on a sandbox network, which a network connect may give.</summary>
    public string EgressAlias { get; init; } = "drover-egress";

    #endregion

    #region Public Methods

    public static GateSettings FromEnvironment(Func<string, string?> read)
    {
        static IReadOnlyList<string> List(string? value, IReadOnlyList<string> fallback) =>
            string.IsNullOrWhiteSpace(value)
                ? fallback
                : [.. value.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)];

        static long Number(string? value, long fallback) =>
            long.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out var parsed) && parsed > 0 ? parsed : fallback;

        var defaults = new GateSettings();

        return new GateSettings
        {
            Images = List(read("DROVER_GATE_IMAGES"), defaults.Images),
            Runtime = string.IsNullOrWhiteSpace(read("DROVER_GATE_RUNTIME")) ? null : read("DROVER_GATE_RUNTIME")!.Trim(),
            Users = List(read("DROVER_GATE_USERS"), defaults.Users),
            MaxMemoryBytes = Number(read("DROVER_GATE_MAX_MEMORY_MB"), defaults.MaxMemoryBytes / (1024 * 1024)) * 1024 * 1024,
            MaxNanoCpus = Number(read("DROVER_GATE_MAX_CPUS"), defaults.MaxNanoCpus / 1_000_000_000) * 1_000_000_000,
            MaxPids = Number(read("DROVER_GATE_MAX_PIDS"), defaults.MaxPids),
        };
    }

    #endregion
}
