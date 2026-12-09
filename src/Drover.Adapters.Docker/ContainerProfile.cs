namespace Drover.Adapters.Docker;

/// <summary>
/// How every sandbox container is made. The hardening is fixed here and not an option: a non-root user, no
/// capabilities, no new privileges, a read-only root with a few writable places, no network, limits on memory, processes
/// and processor time, and never a privileged container, a host path or the Docker socket.
/// </summary>
internal static class ContainerProfile
{
    #region Constants

    public const string User = "user";

    public const string Home = "/home/user";

    private const long Mebibyte = 1024 * 1024;

    private const string TmpOptions = "rw,nosuid,nodev,size=512m,mode=1777";

    private const string RunOptions = "rw,nosuid,nodev,size=16m,mode=1777";

    #endregion

    #region Public Methods

    public static string NameFor(Guid idempotencyKey) => $"drover-{idempotencyKey:N}";

    /// <summary>The home volume, made before the container so the labels that tie it to its group are the adapter's own.</summary>
    public static CreateVolumeRequest BuildVolume(SandboxSpec spec, string name) =>
        new(
            name,
            new Dictionary<string, string>
            {
                [SandboxMetadata.Space] = spec.SpaceId.ToString("D"),
                [SandboxMetadata.Group] = spec.SharingGroupId.ToString("D"),
                [SandboxLabels.Key] = spec.IdempotencyKey.ToString("D"),
                [SandboxLabels.Managed] = "true",
            });

    public static CreateContainerRequest Build(SandboxSpec spec, DockerOptions options, string name, string tokenHash)
    {
        Dictionary<string, string> labels = new()
        {
            [SandboxMetadata.Space] = spec.SpaceId.ToString("D"),
            [SandboxMetadata.Group] = spec.SharingGroupId.ToString("D"),
            [SandboxLabels.Key] = spec.IdempotencyKey.ToString("D"),
            [SandboxLabels.Token] = tokenHash,
            [SandboxLabels.Managed] = "true",
        };
        var memory = (long)MemoryMbFor(spec, options) * Mebibyte;
        var cpus = spec.Cpu ?? options.Cpus;

        return new CreateContainerRequest(
            spec.Image ?? (spec.Desktop ? options.DesktopImage : options.Image),
            User,
            ["tail", "-f", "/dev/null"],
            [$"HOME={Home}", .. spec.Environment.Select(pair => $"{pair.Key}={pair.Value}")],
            labels,
            new HostConfig(
                memory,
                MemorySwap: memory,
                NanoCpus: (long)(cpus * 1_000_000_000),
                PidsLimit: options.PidsLimit,
                CapDrop: ["ALL"],
                SecurityOpt: ["no-new-privileges"],
                ReadonlyRootfs: true,
                NetworkMode: "none",
                Init: true,
                Privileged: false,
                Runtime: string.IsNullOrWhiteSpace(options.Runtime) ? null : options.Runtime.Trim(),
                Tmpfs: new Dictionary<string, string> { ["/tmp"] = TmpOptions, ["/run"] = RunOptions },
                Mounts: [new MountRequest("volume", name, Home)],
                RestartPolicy: new RestartPolicy("no"),
                ShmSize: spec.Desktop ? (long)options.DesktopSharedMemoryMb * Mebibyte : null));
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The bot's own size where it has one, else the operator's default. A desktop never gets less than the operator's
    /// desktop floor: a session and a browser do not run in a small sandbox's memory.
    /// </summary>
    private static int MemoryMbFor(SandboxSpec spec, DockerOptions options) =>
        spec.Desktop
            ? Math.Max(spec.MemoryMb ?? options.DesktopMemoryMb, options.DesktopMemoryMb)
            : spec.MemoryMb ?? options.MemoryMb;

    #endregion
}
