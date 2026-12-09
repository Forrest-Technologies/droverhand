namespace Drover.Adapters.Docker;

/// <summary>
/// Sandboxes as containers on the host's Docker engine, reached through the socket proxy service. One container per
/// sharing group, with a volume for its home folder. Spinning down stops the container (its files stay on the volume,
/// its programs end) and resuming starts it again, so the sweep, not the engine, enforces the idle time.
/// </summary>
public sealed partial class DockerSandboxProvider : ISandboxProvider, ISandboxReadiness, IDisposable
{
    #region Private Fields

    public const string ProviderKind = "docker";

    /// <summary>
    /// Containers share the host's kernel unless the operator sets a stronger runtime, so this is not a hard
    /// boundary. Registration reads this before any provider object exists, and <see cref="Capabilities"/> says the same.
    /// </summary>
    public const bool HardBoundary = false;

    public const string ClientName = "drover-docker";

    private static readonly TimeSpan stopGrace = TimeSpan.FromSeconds(10);

    private static readonly TimeSpan tokenMemory = TimeSpan.FromMinutes(10);

    private static readonly TimeSpan readinessMemory = TimeSpan.FromSeconds(30);

    private readonly DockerOptions options;

    private readonly TimeProvider time;

    private readonly ILogger<DockerSandboxProvider> logger;

    private readonly EngineClient engine;

    private readonly ExecRunner runner;

    private readonly SandboxFiles files;

    private readonly Func<string> tokenSource;

    private readonly SemaphoreSlim creating = new(1, 1);

    private readonly ConcurrentDictionary<string, (string Token, DateTimeOffset At)> recentTokens = new(StringComparer.Ordinal);

    private readonly Lock readinessGate = new();

    private (string? Problem, DateTimeOffset At)? readiness;

    private readonly SandboxCapabilities capabilities;

    #endregion

    #region Constructors

    internal DockerSandboxProvider(
        IHttpClientFactory httpClients,
        IExecConnector connector,
        IOptions<DockerOptions> options,
        TimeProvider time,
        ILogger<DockerSandboxProvider> logger,
        Func<string>? newToken = null)
    {
        tokenSource = newToken ?? NewToken;
        this.options = options.Value;
        capabilities = new()
        {
            Desktop = this.options.OffersDesktop,
            Networks = new HashSet<NetworkAccess> { NetworkAccess.Off },
            PauseKeepsProcesses = false,
            PausesOnItsOwn = false,
            HardBoundary = HardBoundary,
            CpuAtCreate = true,
            MemoryAtCreate = true,
        };
        this.time = time;
        this.logger = logger;
        engine = new EngineClient(httpClients, ClientName, logger);
        runner = new ExecRunner(engine, connector);
        files = new SandboxFiles(runner);
    }

    #endregion

    #region Properties

    public string Kind => ProviderKind;

    public SandboxCapabilities Capabilities => capabilities;

    #endregion

    #region Interface Implementations

    public void Dispose() => creating.Dispose();

    public async Task<SandboxHandle> Create(SandboxSpec spec, CancellationToken cancellationToken)
    {
        if (spec.Desktop && !capabilities.Desktop)
        {
            throw DockerFailures.NotSupported("No desktop image is set, so this server cannot make a sandbox with a screen.");
        }

        if (spec.Network.Access is not NetworkAccess.Off)
        {
            throw DockerFailures.NotSupported("Docker sandboxes have no network yet, so only a closed network can be set.");
        }

        await creating.WaitAsync(cancellationToken);

        try
        {
            await RequireDesktopImage(spec, cancellationToken);

            return await CreateOrFind(spec, cancellationToken);
        }
        finally
        {
            creating.Release();
        }
    }

    public async Task<SandboxInfo> Describe(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await Find(sandbox, cancellationToken) is not { } container)
        {
            return new SandboxInfo(ProviderSandboxState.Gone, new Dictionary<string, string>(), null);
        }

        return new SandboxInfo(
            container.State is { Running: true } ? ProviderSandboxState.Running : ProviderSandboxState.Paused,
            new Dictionary<string, string>
            {
                [SandboxMetadata.Space] = sandbox.SpaceId.ToString("D"),
                [SandboxMetadata.Group] = sandbox.SharingGroupId.ToString("D"),
            },
            null);
    }

    /// <summary>
    /// Only the check. Docker has no idle timer, so nothing here holds a deadline: Drover's row does, and its sweep
    /// stops a sandbox whose time has run out.
    /// </summary>
    public async Task KeepAlive(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken) =>
        _ = await FindExisting(sandbox, cancellationToken);

    public async Task Pause(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await FindExisting(sandbox, cancellationToken) is { State.Running: true })
        {
            await engine.StopContainer(sandbox.ProviderSandboxId, stopGrace, cancellationToken);
            logger.LogInformation("Stopped sandbox container {Container}", sandbox.ProviderSandboxId);
        }
    }

    public async Task<SandboxHandle> Resume(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken)
    {
        var container = await FindExisting(sandbox, cancellationToken);
        var wasPaused = container.State is not { Running: true };

        if (wasPaused)
        {
            await engine.StartContainer(sandbox.ProviderSandboxId, cancellationToken);
            logger.LogInformation("Started sandbox container {Container}", sandbox.ProviderSandboxId);
        }

        return sandbox with { WasPaused = wasPaused };
    }

    public async Task Destroy(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await Find(sandbox, cancellationToken) is not null)
        {
            await engine.RemoveContainer(sandbox.ProviderSandboxId, cancellationToken);
        }

        await RemoveVolumeOf(sandbox, cancellationToken);
        recentTokens.TryRemove(sandbox.ProviderSandboxId, out _);
        logger.LogInformation("Destroyed sandbox container {Container}", sandbox.ProviderSandboxId);
    }

    public async IAsyncEnumerable<CommandOutput> Run(
        SandboxHandle sandbox,
        CommandRequest command,
        [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        await FindRunning(sandbox, cancellationToken);
        await using var run = await CommandRun.Start(runner, sandbox.ProviderSandboxId, command, logger, cancellationToken);

        yield return new CommandStarted(run.Pid);

        while (await run.Next(cancellationToken) is { } output)
        {
            yield return output;
        }
    }

    public async Task<Stream> ReadFile(SandboxHandle sandbox, string path, CancellationToken cancellationToken)
    {
        await FindRunning(sandbox, cancellationToken);

        return await files.Read(sandbox.ProviderSandboxId, path, cancellationToken);
    }

    public async Task WriteFile(SandboxHandle sandbox, string path, Stream content, CancellationToken cancellationToken)
    {
        await FindRunning(sandbox, cancellationToken);
        await files.Write(sandbox.ProviderSandboxId, path, content, cancellationToken);
    }

    public async Task<IReadOnlyList<SandboxEntry>> ListFiles(SandboxHandle sandbox, string path, CancellationToken cancellationToken)
    {
        await FindRunning(sandbox, cancellationToken);

        return await files.List(sandbox.ProviderSandboxId, path, cancellationToken);
    }

    /// <summary>A closed network is the only setting, and the container already has it. Anything else is refused after the check.</summary>
    public async Task SetNetworkPolicy(SandboxHandle sandbox, NetworkPolicy policy, CancellationToken cancellationToken)
    {
        _ = await FindExisting(sandbox, cancellationToken);

        if (policy.Access is not NetworkAccess.Off)
        {
            throw DockerFailures.NotSupported("Docker sandboxes have no network yet, so only a closed network can be set.");
        }
    }

    public async Task<string?> Problem(CancellationToken cancellationToken)
    {
        lock (readinessGate)
        {
            if (readiness is { } known && time.GetUtcNow() - known.At < readinessMemory)
            {
                return known.Problem;
            }
        }

        var problem = await Probe(cancellationToken);

        lock (readinessGate)
        {
            readiness = (problem, time.GetUtcNow());
        }

        return problem;
    }

    #endregion

    #region Creation

    /// <summary>
    /// A screen needs the desktop image, which only the operator builds. Looked for before the volume is made, so a
    /// missing image leaves nothing behind and says what to run.
    /// </summary>
    private async Task RequireDesktopImage(SandboxSpec spec, CancellationToken cancellationToken)
    {
        if (spec.Desktop && spec.Image is null && !await engine.HasImage(options.DesktopImage, cancellationToken))
        {
            throw DockerFailures.NoDesktopImage();
        }
    }

    private async Task<SandboxHandle> CreateOrFind(SandboxSpec spec, CancellationToken cancellationToken)
    {
        var name = ContainerProfile.NameFor(spec.IdempotencyKey);

        // Two tries: a second server may make the container between the look and the creation.
        for (var attempt = 0; attempt < 2; attempt++)
        {
            if ((await engine.ListByKey(spec.IdempotencyKey, cancellationToken)).Count > 0)
            {
                if (await Remembered(spec, name, cancellationToken) is { } known)
                {
                    return known;
                }

                // The token was only ever returned to the caller of the first creation and is stored as a hash, so it
                // cannot be read back. The container is made again around the same volume, with a new token.
                await engine.RemoveContainer(name, cancellationToken);
            }

            var token = tokenSource();
            var request = ContainerProfile.Build(spec, options, name, HashOf(token));
            await engine.CreateVolume(ContainerProfile.BuildVolume(spec, name), cancellationToken);

            if (await engine.CreateContainer(name, request, cancellationToken) is null)
            {
                continue;
            }

            await StartOrRemove(name, cancellationToken);
            Remember(name, token);
            logger.LogInformation("Created sandbox container {Container} for sharing group {SharingGroupId}", name, spec.SharingGroupId);

            return new SandboxHandle(name, spec.SpaceId, spec.SharingGroupId, token);
        }

        throw new SandboxProviderException(SandboxFailure.Conflict, "The sandbox is being made by another request. Try again shortly.");
    }

    /// <summary>A repeated creation by this server, soon after the first, gets the same sandbox and the same token back.</summary>
    private async Task<SandboxHandle?> Remembered(SandboxSpec spec, string name, CancellationToken cancellationToken)
    {
        var handle = new SandboxHandle(name, spec.SpaceId, spec.SharingGroupId, string.Empty);

        if (await Find(handle, cancellationToken) is null)
        {
            return null;
        }

        return recentTokens.TryGetValue(name, out var recent) && time.GetUtcNow() - recent.At < tokenMemory
            ? handle with { AccessToken = recent.Token }
            : null;
    }

    private async Task StartOrRemove(string name, CancellationToken cancellationToken)
    {
        try
        {
            await engine.StartContainer(name, cancellationToken);
        }
        catch
        {
            // A container that cannot start is of no use and would block the next try's name.
            await engine.RemoveContainer(name, CancellationToken.None);
            throw;
        }
    }

    private void Remember(string name, string token)
    {
        var now = time.GetUtcNow();

        foreach (var old in recentTokens.Where(entry => now - entry.Value.At >= tokenMemory).Select(entry => entry.Key))
        {
            recentTokens.TryRemove(old, out _);
        }

        recentTokens[name] = (token, now);
    }

    #endregion

    #region Metadata Check

    /// <summary>The container of a handle that must exist and be running, whose token must be the one it was made with.</summary>
    private async Task<ContainerReply> FindRunning(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        var container = await FindExisting(sandbox, cancellationToken);

        if (!TokenMatches(container, sandbox.AccessToken))
        {
            logger.LogWarning("Refused sandbox {Container}: the access token is not the one it was made with", sandbox.ProviderSandboxId);
            throw DockerFailures.Unauthorized();
        }

        return container.State is { Running: true } ? container : throw DockerFailures.NotRunning();
    }

    private async Task<ContainerReply> FindExisting(SandboxHandle sandbox, CancellationToken cancellationToken) =>
        await Find(sandbox, cancellationToken) ?? throw DockerFailures.FromStatus(404, null);

    /// <summary>
    /// The engine's record of the handle's container, or null when it is gone. A name that is not the adapter's shape is
    /// refused before it reaches a path, and a record whose space or group differ from the handle's is refused.
    /// </summary>
    private async Task<ContainerReply?> Find(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (!ContainerName().IsMatch(sandbox.ProviderSandboxId))
        {
            throw DockerFailures.HandleMismatch();
        }

        var container = await engine.InspectContainer(sandbox.ProviderSandboxId, cancellationToken);

        if (container is not null && !Matches(container.Config?.Labels, sandbox))
        {
            logger.LogWarning(
                "Refused sandbox {Container}: the engine's labels do not match the handle for space {SpaceId}",
                sandbox.ProviderSandboxId,
                sandbox.SpaceId);
            throw DockerFailures.HandleMismatch();
        }

        return container;
    }

    private static bool Matches(IReadOnlyDictionary<string, string>? labels, SandboxHandle sandbox) =>
        labels is not null
        && labels.GetValueOrDefault(SandboxLabels.Managed) == "true"
        && labels.GetValueOrDefault(SandboxMetadata.Space) == sandbox.SpaceId.ToString("D")
        && labels.GetValueOrDefault(SandboxMetadata.Group) == sandbox.SharingGroupId.ToString("D");

    private static bool TokenMatches(ContainerReply container, string token) =>
        container.Config?.Labels?.GetValueOrDefault(SandboxLabels.Token) is { } stored
        && CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(stored), Encoding.ASCII.GetBytes(HashOf(token)));

    private async Task RemoveVolumeOf(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await engine.InspectVolume(sandbox.ProviderSandboxId, cancellationToken) is not { } volume)
        {
            return;
        }

        if (!Matches(volume.Labels, sandbox))
        {
            throw DockerFailures.HandleMismatch();
        }

        await engine.RemoveVolume(sandbox.ProviderSandboxId, cancellationToken);
    }

    #endregion

    #region Readiness

    /// <summary>Asks the engine, then looks for the image. The words are the ones a person acts on.</summary>
    private async Task<string?> Probe(CancellationToken cancellationToken)
    {
        try
        {
            await engine.Ping(cancellationToken);

            return await engine.HasImage(options.Image, cancellationToken) ? null : DockerFailures.NoImageText;
        }
        catch (SandboxProviderException failure)
        {
            return failure.Message;
        }
    }

    #endregion

    #region Tokens

    /// <summary>256 random bits, as URL-safe text.</summary>
    private static string NewToken() => Base64Url(RandomNumberGenerator.GetBytes(32));

    private static string HashOf(string token) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(token)));

    private static string Base64Url(byte[] bytes) =>
        Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');

    /// <summary>The adapter's container names: <c>drover-</c> and the creation key without dashes.</summary>
    [GeneratedRegex("^drover-[0-9a-f]{32}$")]
    private static partial Regex ContainerName();

    #endregion
}
