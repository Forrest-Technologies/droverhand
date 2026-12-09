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

    /// <summary>The name the server answers to on each sandbox's network.</summary>
    public const string EgressAlias = "drover-egress";

    private const long Mebibyte = 1024 * 1024;

    /// <summary>What an engine reports for a container made without a shared memory size, which Rebuild must not copy as if it were a choice.</summary>
    private const long EngineDefaultShm = 64 * Mebibyte;

    private static readonly string[] proxyVariables = ["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "NO_PROXY", "no_proxy"];

    // /tmp runs programs: build tools, test runners and installers run what they unpack there, and the home folder runs
    // programs anyway, so leaving it out would only break them. It never honors setuid or device files.
    private const string TmpOptions = "rw,exec,nosuid,nodev,size=512m,mode=1777";

    private const string RunOptions = "rw,nosuid,nodev,size=16m,mode=1777";

    private static readonly Dictionary<string, string> tmpfsOptions = new() { ["/tmp"] = TmpOptions, ["/run"] = RunOptions };

    #endregion

    #region Public Methods

    public static string NameFor(Guid idempotencyKey) => $"drover-{idempotencyKey:N}";

    /// <summary>
    /// The home volume, made before the container so the labels that tie it to its group are the adapter's own. It also
    /// keeps how <paramref name="container"/> is made (image, size, environment), which never changes for the life of
    /// the sandbox, so a container removed by something else can be made again around it (<see cref="Remake"/>).
    /// </summary>
    public static CreateVolumeRequest BuildVolume(SandboxSpec spec, string name, CreateContainerRequest container)
    {
        Dictionary<string, string> labels = new()
        {
            [SandboxMetadata.Space] = spec.SpaceId.ToString("D"),
            [SandboxMetadata.Group] = spec.SharingGroupId.ToString("D"),
            [SandboxLabels.Key] = spec.IdempotencyKey.ToString("D"),
            [SandboxLabels.Managed] = "true",
            [SandboxLabels.Image] = container.Image,
            [SandboxLabels.Memory] = container.HostConfig.Memory.ToString(CultureInfo.InvariantCulture),
            [SandboxLabels.NanoCpus] = container.HostConfig.NanoCpus.ToString(CultureInfo.InvariantCulture),
        };

        if (container.HostConfig.ShmSize is { } shm)
        {
            labels[SandboxLabels.ShmSize] = shm.ToString(CultureInfo.InvariantCulture);
        }

        var environment = WithoutProxy(container.Env).Where(entry => entry != $"HOME={Home}").ToList();

        if (environment.Count > 0)
        {
            labels[SandboxLabels.Environment] = JsonSerializer.Serialize(environment);
        }

        return new(name, labels);
    }

    /// <summary>The network of a sandbox that has one: its own, named for its creation key. Always <c>drover-net-</c> and 32 hex digits.</summary>
    public static string NetworkFor(string containerName) => $"drover-net-{containerName["drover-".Length..]}";

    /// <summary>The settings that point a sandbox at Drover's egress proxy. The token is a secret: only the container's environment holds it.</summary>
    public static IEnumerable<string> ProxyEnvironment(Guid sandboxId, string token, int port)
    {
        var proxy = $"http://sbx-{sandboxId:D}:{token}@{EgressAlias}:{port}";

        return
        [
            $"HTTPS_PROXY={proxy}",
            $"HTTP_PROXY={proxy}",
            $"https_proxy={proxy}",
            $"http_proxy={proxy}",
            "NO_PROXY=localhost,127.0.0.1",
            "no_proxy=localhost,127.0.0.1",
        ];
    }

    /// <summary>The environment without any proxy setting, for a sandbox that is made again with its network closed.</summary>
    public static IEnumerable<string> WithoutProxy(IEnumerable<string> environment) =>
        environment.Where(entry => !proxyVariables.Contains(entry[..Math.Max(0, entry.IndexOf('=', StringComparison.Ordinal))], StringComparer.Ordinal));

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
        var networked = spec.Network.Access is not NetworkAccess.Off && spec.EgressToken is not null;
        var proxy = networked ? ProxyEnvironment(spec.IdempotencyKey, spec.EgressToken!, options.EgressPort).ToList() : [];

        return Assemble(
            spec.Image ?? (spec.Desktop ? options.DesktopImage : options.Image),
            labels,
            [$"HOME={Home}", .. spec.Environment.Select(pair => $"{pair.Key}={pair.Value}"), .. proxy],
            networked ? NetworkFor(name) : "none",
            options,
            name,
            (long)MemoryMbFor(spec, options) * Mebibyte,
            (long)((spec.Cpu ?? options.Cpus) * 1_000_000_000),
            spec.Desktop ? (long)options.DesktopSharedMemoryMb * Mebibyte : null);
    }

    /// <summary>
    /// The same container made again around the same volume: the old one's image, size, shared memory, labels and
    /// environment, with the proxy settings taken out and, when it gets a network, put back with <paramref name="egressToken"/>.
    /// </summary>
    public static CreateContainerRequest Rebuild(ContainerReply old, DockerOptions options, string name, Guid sandboxId, string? egressToken)
    {
        var environment = WithoutProxy(old.Config?.Env ?? [$"HOME={Home}"]).ToList();

        if (egressToken is not null)
        {
            environment.AddRange(ProxyEnvironment(sandboxId, egressToken, options.EgressPort));
        }

        var host = old.HostConfig;

        return Assemble(
            old.Config?.Image ?? options.Image,
            new Dictionary<string, string>(old.Config?.Labels ?? new Dictionary<string, string>()),
            environment,
            egressToken is null ? "none" : NetworkFor(name),
            options,
            name,
            host?.Memory is > 0 ? host.Memory.Value : (long)options.MemoryMb * Mebibyte,
            host?.NanoCpus is > 0 ? host.NanoCpus.Value : (long)(options.Cpus * 1_000_000_000),
            host?.ShmSize is > EngineDefaultShm ? host.ShmSize : null);
    }

    /// <summary>
    /// The same container made again from what its image name stands for now: its settings, network and volume as they
    /// were, its proxy setting included.
    /// </summary>
    public static CreateContainerRequest Renew(ContainerReply old, DockerOptions options, string name)
    {
        var host = old.HostConfig;

        return Assemble(
            old.Config?.Image ?? options.Image,
            new Dictionary<string, string>(old.Config?.Labels ?? new Dictionary<string, string>()),
            old.Config?.Env ?? [$"HOME={Home}"],
            host?.NetworkMode ?? "none",
            options,
            name,
            host?.Memory is > 0 ? host.Memory.Value : (long)options.MemoryMb * Mebibyte,
            host?.NanoCpus is > 0 ? host.NanoCpus.Value : (long)(options.Cpus * 1_000_000_000),
            host?.ShmSize is > EngineDefaultShm ? host.ShmSize : null);
    }

    /// <summary>
    /// The container of a stopped sandbox made again around its home volume, after something other than the adapter
    /// removed it. Everything comes from the volume's labels: its group, image, size and environment, with the hash
    /// of the handle's token. It is made with no network: the broker sets the bot's network again on every resume of a
    /// stopped sandbox, and that gives it back its own network and a fresh proxy credential. A volume made before
    /// the labels were kept gets the operator's defaults.
    /// </summary>
    public static CreateContainerRequest Remake(IReadOnlyDictionary<string, string> volume, DockerOptions options, string name, string tokenHash)
    {
        Dictionary<string, string> labels = new()
        {
            [SandboxMetadata.Space] = volume[SandboxMetadata.Space],
            [SandboxMetadata.Group] = volume[SandboxMetadata.Group],
            [SandboxLabels.Key] = volume.GetValueOrDefault(SandboxLabels.Key) ?? string.Empty,
            [SandboxLabels.Token] = tokenHash,
            [SandboxLabels.Managed] = "true",
        };
        var environment = volume.GetValueOrDefault(SandboxLabels.Environment) is { } kept
            ? JsonSerializer.Deserialize<List<string>>(kept) ?? []
            : [];

        return Assemble(
            volume.GetValueOrDefault(SandboxLabels.Image) ?? options.Image,
            labels,
            [$"HOME={Home}", .. WithoutProxy(environment)],
            "none",
            options,
            name,
            Number(volume, SandboxLabels.Memory) ?? (long)options.MemoryMb * Mebibyte,
            Number(volume, SandboxLabels.NanoCpus) ?? (long)(options.Cpus * 1_000_000_000),
            Number(volume, SandboxLabels.ShmSize));
    }

    /// <summary>
    /// Whether the parts of the host settings this profile owns are still what it makes now. A container made before
    /// the profile changed (such as the options of its <c>/tmp</c>) is out of date and is made again when it next starts.
    /// </summary>
    public static bool IsCurrent(ContainerReply container) =>
        container.HostConfig?.Tmpfs is { } tmpfs
        && tmpfs.Count == tmpfsOptions.Count
        && tmpfsOptions.All(entry => tmpfs.GetValueOrDefault(entry.Key) == entry.Value);

    private static CreateContainerRequest Assemble(
        string image,
        IReadOnlyDictionary<string, string> labels,
        IReadOnlyList<string> environment,
        string networkMode,
        DockerOptions options,
        string name,
        long memory,
        long nanoCpus,
        long? shmSize) =>
        new(
            image,
            User,
            ["tail", "-f", "/dev/null"],
            environment,
            labels,
            new HostConfig(
                memory,
                MemorySwap: memory,
                NanoCpus: nanoCpus,
                PidsLimit: options.PidsLimit,
                CapDrop: ["ALL"],
                SecurityOpt: ["no-new-privileges"],
                ReadonlyRootfs: true,
                NetworkMode: networkMode,
                Init: true,
                Privileged: false,
                Runtime: string.IsNullOrWhiteSpace(options.Runtime) ? null : options.Runtime.Trim(),
                Tmpfs: tmpfsOptions,
                Mounts: [new MountRequest("volume", name, Home)],
                RestartPolicy: new RestartPolicy("no"),
                ShmSize: shmSize));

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


    private static long? Number(IReadOnlyDictionary<string, string> labels, string name) =>
        long.TryParse(labels.GetValueOrDefault(name), NumberStyles.None, CultureInfo.InvariantCulture, out var number) && number > 0 ? number : null;

    #endregion
}
