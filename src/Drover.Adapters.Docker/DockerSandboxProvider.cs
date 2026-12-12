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

    private readonly SandboxNetworks networks;

    private SandboxCapabilities capabilities;

    private string? note;

    /// <summary>
    /// Whether the last settle found out where the server is: in a container or not. Until it has, and after one that
    /// failed on the engine, a network is not refused as unsupported, only put off (<see cref="DockerFailures.Starting"/>).
    /// </summary>
    private bool settled;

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
        capabilities = Claims(networked: this.options.EgressPort > 0);
        this.time = time;
        this.logger = logger;
        engine = new EngineClient(httpClients, ClientName, logger);
        runner = new ExecRunner(engine, connector);
        files = new SandboxFiles(runner);
        networks = new SandboxNetworks(engine, this.options, logger);
        note = this.options.EgressPort > 0 ? null : DockerFailures.NoProxyText;
    }

    #endregion

    #region Properties

    public string Kind => ProviderKind;

    /// <summary>
    /// Every setting, with egress locked to Drover's proxy, while the proxy is on and the server is in a container on
    /// this engine or is not known yet not to be (before the first <see cref="Settle"/>, or after one the engine
    /// failed). Off alone once the server is found not to be in a container, or when the proxy is off.
    /// </summary>
    public SandboxCapabilities Capabilities => Volatile.Read(ref capabilities);

    public string? Note => Volatile.Read(ref note);

    #endregion

    #region Interface Implementations

    public void Dispose() => creating.Dispose();

    public async Task<SandboxHandle> Create(SandboxSpec spec, CancellationToken cancellationToken)
    {
        if (spec.Desktop && !Capabilities.Desktop)
        {
            throw DockerFailures.NotSupported("No desktop image is set, so this server cannot make a sandbox with a screen.");
        }

        if (spec.Network.Access is not NetworkAccess.Off)
        {
            RequireNetwork(spec.EgressToken);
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
        var container = await Find(sandbox, cancellationToken);

        if (container is null && await FindVolume(sandbox, cancellationToken) is null)
        {
            return new SandboxInfo(ProviderSandboxState.Gone, new Dictionary<string, string>(), null);
        }

        return new SandboxInfo(
            container?.State is { Running: true } ? ProviderSandboxState.Running : ProviderSandboxState.Paused,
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
        _ = await FindOrStopped(sandbox, cancellationToken);

    /// <summary>Stops the container. One that something else removed is already stopped: its home volume is kept as it is.</summary>
    public async Task Pause(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await FindOrStopped(sandbox, cancellationToken) is { State.Running: true })
        {
            await engine.StopContainer(sandbox.ProviderSandboxId, stopGrace, cancellationToken);
            logger.LogInformation("Stopped sandbox container {Container}", sandbox.ProviderSandboxId);
        }
    }

    /// <summary>
    /// Starts a stopped container, renewed first when it is out of date (<see cref="Renew"/>). A stopped container that
    /// something else removed, such as a host-wide prune of stopped containers, is made again around its home volume
    /// (<see cref="Remake"/>), so the files stay and the sandbox reads as resumed from a pause.
    /// </summary>
    public async Task<SandboxHandle> Resume(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken)
    {
        try
        {
            return await ResumeExisting(sandbox, cancellationToken);
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
        {
            if (await Find(sandbox, cancellationToken) is not null || await FindVolume(sandbox, cancellationToken) is not null)
            {
                throw DockerFailures.Changing();
            }

            throw;
        }
    }

    private async Task<SandboxHandle> ResumeExisting(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        var container = await FindOrStopped(sandbox, cancellationToken) ?? await Remake(sandbox, cancellationToken);
        var wasPaused = container.State is not { Running: true };

        if (wasPaused)
        {
            container = await StartStopped(sandbox, container, cancellationToken);
        }

        await KeepNetworkAttached(container, cancellationToken);

        return sandbox with { WasPaused = wasPaused };
    }

    public async Task Destroy(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        var existing = await Find(sandbox, cancellationToken);

        if (existing is not null)
        {
            await engine.RemoveContainer(sandbox.ProviderSandboxId, cancellationToken);
        }

        await RemoveVolumeOf(sandbox, cancellationToken);

        // A container that is gone may have had a network, so one is looked for whenever the adapter manages them.
        if (existing is null ? networks.Ready : IsNetworked(existing))
        {
            await networks.Remove(sandbox.ProviderSandboxId, cancellationToken);
        }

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

    public Task SetNetworkPolicy(SandboxHandle sandbox, NetworkPolicy policy, CancellationToken cancellationToken) =>
        SetNetworkPolicy(sandbox, policy, null, cancellationToken);

    /// <summary>
    /// Off and any other setting differ by the container's network, which cannot change on a live container, so it is
    /// made again around the same volume: files stay, running programs end, as on a pause. Named hosts and open differ
    /// only in what the proxy allows, which it reads from the bot's setting on every connection, so nothing changes here.
    /// </summary>
    public async Task SetNetworkPolicy(SandboxHandle sandbox, NetworkPolicy policy, string? egressToken, CancellationToken cancellationToken)
    {
        var container = await FindExisting(sandbox, cancellationToken);
        var networked = IsNetworked(container);

        if (policy.Access is NetworkAccess.Off)
        {
            if (networked)
            {
                await Recreate(sandbox, container, egressToken: null, cancellationToken);
            }

            return;
        }

        RequireNetwork(egressToken);

        if (networked)
        {
            _ = await networks.Ensure(sandbox.ProviderSandboxId, KeyOf(container), cancellationToken);
            return;
        }

        await Recreate(sandbox, container, egressToken, cancellationToken);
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
            var networked = request.HostConfig.NetworkMode != "none";
            await engine.CreateVolume(ContainerProfile.BuildVolume(spec, name, request), cancellationToken);

            if (networked)
            {
                _ = await networks.Ensure(name, spec.IdempotencyKey, cancellationToken);
            }

            try
            {
                if (await engine.CreateContainer(name, request, cancellationToken) is null)
                {
                    continue;
                }

                await StartOrRemove(name, cancellationToken);
            }
            catch
            {
                if (networked)
                {
                    await networks.Remove(name, CancellationToken.None);
                }

                throw;
            }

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

    /// <summary>
    /// Makes the container of a stopped sandbox again around its home volume, which something other than the adapter
    /// removed while it was stopped. The volume's labels say how (<see cref="ContainerProfile.Remake"/>), and the
    /// handle's token is kept, so nothing changes in the vault. Returns the container, stopped, for the caller to start.
    /// </summary>
    private async Task<ContainerReply> Remake(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        await creating.WaitAsync(cancellationToken);

        try
        {
            var name = sandbox.ProviderSandboxId;

            // Another resume may have made it while this one waited.
            if (await Find(sandbox, cancellationToken) is { } made)
            {
                return made;
            }

            var volume = await FindVolume(sandbox, cancellationToken) ?? throw DockerFailures.FromStatus(404, null);
            var request = ContainerProfile.Remake(volume.Labels!, options, name, HashOf(sandbox.AccessToken));

            if (await engine.CreateContainer(name, request, cancellationToken) is null)
            {
                throw new SandboxProviderException(SandboxFailure.Conflict, "The sandbox is being made by another request. Try again shortly.");
            }

            logger.LogWarning("Sandbox container {Container} was removed while it was stopped; it is made again around its home folder", name);

            return await FindExisting(sandbox, cancellationToken);
        }
        finally
        {
            creating.Release();
        }
    }

    /// <summary>
    /// Starts a stopped sandbox. A host cleanup can remove the container after it was inspected but before its start
    /// or renewal. When its named home volume remains, make the container around that volume and try once more rather
    /// than reporting the whole sandbox and its files gone.
    /// </summary>
    private async Task<ContainerReply> StartStopped(
        SandboxHandle sandbox,
        ContainerReply container,
        CancellationToken cancellationToken)
    {
        try
        {
            await StartStoppedOnce(sandbox, container, cancellationToken);
            return container;
        }
        catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.NotFound)
        {
            logger.LogWarning(
                "Sandbox container {Container} disappeared while it was resuming; its home volume is checked before it is called lost",
                sandbox.ProviderSandboxId);
            var recovered = await Remake(sandbox, cancellationToken);

            if (recovered.State is not { Running: true })
            {
                await StartStoppedOnce(sandbox, recovered, cancellationToken);
            }

            return recovered;
        }
    }

    private async Task StartStoppedOnce(
        SandboxHandle sandbox,
        ContainerReply container,
        CancellationToken cancellationToken)
    {
        await Renew(container, sandbox.ProviderSandboxId, cancellationToken);
        await engine.StartContainer(sandbox.ProviderSandboxId, cancellationToken);
        logger.LogInformation("Started sandbox container {Container}", sandbox.ProviderSandboxId);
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

    #region Networks

    private SandboxCapabilities Claims(bool networked)
    {
        HashSet<NetworkAccess> offered = [NetworkAccess.Off];

        if (networked)
        {
            offered.Add(NetworkAccess.Allowlist);
            offered.Add(NetworkAccess.Open);
        }

        return new SandboxCapabilities
        {
            Desktop = options.OffersDesktop,
            Networks = offered,
            CanLockEgress = networked,
            PauseKeepsProcesses = false,
            PausesOnItsOwn = false,
            HardBoundary = HardBoundary,
            CpuAtCreate = true,
            MemoryAtCreate = true,
        };
    }

    /// <summary>
    /// Finds the server's own container and, when it is there, offers every network setting. Runs at start and then
    /// every few minutes: it also removes the networks of sandboxes that are gone and gives the server back to the
    /// networks of those that are not, which a server made again has lost. A server outside a container keeps Off
    /// alone and says why. Takes the creation gate, so it never removes a network a creation has just made.
    /// </summary>
    public async Task Settle(CancellationToken cancellationToken)
    {
        if (options.EgressPort <= 0)
        {
            return;
        }

        await creating.WaitAsync(cancellationToken);

        try
        {
            if (!await networks.FindServer(cancellationToken))
            {
                if (Volatile.Read(ref note) != DockerFailures.NoNetworkText)
                {
                    logger.LogInformation("The server is not running in a container on this Docker host, so Docker sandboxes have no network");
                }

                Volatile.Write(ref capabilities, Claims(networked: false));
                Volatile.Write(ref note, DockerFailures.NoNetworkText);
                Volatile.Write(ref settled, true);

                return;
            }

            await networks.Settle(cancellationToken);
            Volatile.Write(ref capabilities, Claims(networked: true));
            Volatile.Write(ref note, null);
            Volatile.Write(ref settled, true);
        }
        catch (SandboxProviderException) when (!networks.Ready)
        {
            // The engine did not say where the server is, which is no answer: a bot's network setting is not called
            // unsupported for it, and a sandbox with a network waits for the next settle.
            Volatile.Write(ref capabilities, Claims(networked: true));
            Volatile.Write(ref note, null);
            Volatile.Write(ref settled, false);
            throw;
        }
        finally
        {
            creating.Release();
        }
    }

    /// <summary>
    /// Refuses a network the adapter cannot give: the proxy is off, the server was found not to be in a container, or no
    /// egress credential came with the request. One asked for before the server has been looked for is put off.
    /// </summary>
    private void RequireNetwork(string? egressToken)
    {
        if (!networks.Ready)
        {
            if (options.EgressPort <= 0)
            {
                throw DockerFailures.NotSupported(DockerFailures.NoProxyText);
            }

            throw Volatile.Read(ref settled) ? DockerFailures.NotSupported(DockerFailures.NoNetworkText) : DockerFailures.Starting();
        }

        if (egressToken is null)
        {
            throw new SandboxProviderException(SandboxFailure.Rejected, "A sandbox with a network needs the credential for Drover's egress proxy.");
        }
    }

    private static bool IsNetworked(ContainerReply container) =>
        container.HostConfig?.NetworkMode is { } mode && mode.StartsWith("drover-net-", StringComparison.Ordinal);

    private static Guid KeyOf(ContainerReply container) =>
        Guid.TryParse(container.Config?.Labels?.GetValueOrDefault(SandboxLabels.Key), out var key)
            ? key
            : throw DockerFailures.HandleMismatch();

    /// <summary>
    /// Makes the container again with the other network mode, around the same volume. The old one is stopped and
    /// renamed first and removed only after the new one is running. If the new one fails, it is removed and the old one
    /// is named and started again, so a failed change leaves the sandbox as it was.
    /// </summary>
    private async Task Recreate(SandboxHandle sandbox, ContainerReply old, string? egressToken, CancellationToken cancellationToken)
    {
        await creating.WaitAsync(cancellationToken);

        try
        {
            var name = sandbox.ProviderSandboxId;
            var key = KeyOf(old);
            var wasRunning = old.State is { Running: true };
            var request = ContainerProfile.Rebuild(old, options, name, key, egressToken);

            if (egressToken is not null)
            {
                _ = await networks.Ensure(name, key, cancellationToken);
            }

            var parked = $"drover-{Guid.NewGuid():N}";

            if (wasRunning)
            {
                await engine.StopContainer(name, stopGrace, cancellationToken);
            }

            await engine.RenameContainer(name, parked, cancellationToken);

            try
            {
                if (await engine.CreateContainer(name, request, cancellationToken) is null)
                {
                    throw DockerFailures.NetworkSetup();
                }

                if (wasRunning)
                {
                    await engine.StartContainer(name, cancellationToken);
                }
            }
            catch (SandboxProviderException failure)
            {
                logger.LogWarning("Making sandbox {Container} again failed: {Failure}. The old one is put back", name, failure.Failure);
                await PutBack(name, parked, wasRunning);
                throw DockerFailures.NetworkSetup();
            }

            await RemoveParked(parked);

            if (egressToken is null)
            {
                await networks.Remove(name, cancellationToken);
            }

            logger.LogInformation("Made sandbox container {Container} again with its network {Mode}", name, egressToken is null ? "closed" : "open to the proxy");
        }
        finally
        {
            creating.Release();
        }
    }

    /// <summary>
    /// Makes a stopped sandbox again when its image name now stands for a newer image than the one it was made from,
    /// or when its host settings are not what the profile makes now (<see cref="ContainerProfile.IsCurrent"/>), so a
    /// rebuilt image or a changed profile reaches sandboxes made before it. Its settings, network and home folder
    /// volume stay. A failed renewal puts the old container back, and it starts as before.
    /// </summary>
    private async Task Renew(ContainerReply container, string name, CancellationToken cancellationToken)
    {
        var image = container.Config?.Image;
        var newer = container.Image is not null
            && image is not null
            && await engine.ImageId(image, cancellationToken) is { } current
            && current != container.Image;

        if (!newer && ContainerProfile.IsCurrent(container))
        {
            return;
        }

        await creating.WaitAsync(cancellationToken);

        try
        {
            var parked = $"drover-{Guid.NewGuid():N}";
            await engine.RenameContainer(name, parked, cancellationToken);

            try
            {
                if (await engine.CreateContainer(name, ContainerProfile.Renew(container, options, name), cancellationToken) is null)
                {
                    throw DockerFailures.NetworkSetup();
                }
            }
            catch (SandboxProviderException failure)
            {
                logger.LogWarning("Renewing sandbox {Container} failed: {Failure}. The old one is put back", name, failure.Failure);
                await PutBack(name, parked, wasRunning: false);

                return;
            }

            await RemoveParked(parked);
            logger.LogInformation(
                "Made sandbox container {Container} again {Reason}", name, newer ? "from a newer image" : "with the current host settings");
        }
        finally
        {
            creating.Release();
        }
    }

    private async Task PutBack(string name, string parked, bool wasRunning)
    {
        try
        {
            await engine.RemoveContainer(name, CancellationToken.None);
            await engine.RenameContainer(parked, name, CancellationToken.None);

            if (wasRunning)
            {
                await engine.StartContainer(name, CancellationToken.None);
            }
        }
        catch (SandboxProviderException failure)
        {
            logger.LogError("Sandbox {Container} could not be put back after a failed change: {Failure}", name, failure.Failure);
        }
    }

    private async Task RemoveParked(string parked)
    {
        try
        {
            await engine.RemoveContainer(parked, CancellationToken.None);
        }
        catch (SandboxProviderException failure)
        {
            logger.LogWarning("A stopped copy of a sandbox container could not be removed: {Failure}", failure.Failure);
        }
    }

    /// <summary>A resumed sandbox on its own network gets the server back, which a server made again has lost. A failure leaves it with no route.</summary>
    private async Task KeepNetworkAttached(ContainerReply container, CancellationToken cancellationToken)
    {
        if (!IsNetworked(container) || !networks.Ready)
        {
            return;
        }

        try
        {
            _ = await networks.Ensure(container.Name?.TrimStart('/') ?? string.Empty, KeyOf(container), cancellationToken);
        }
        catch (SandboxProviderException failure)
        {
            logger.LogWarning("The network of a resumed sandbox is not attached: {Failure}", failure.Failure);
        }
    }

    #endregion

    #region Metadata Check

    /// <summary>The container of a handle that must exist and be running, whose token must be the one it was made with.</summary>
    private async Task<ContainerReply> FindRunning(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        // A container removed while it was stopped is a stopped sandbox, which a resume makes again.
        var container = await FindOrStopped(sandbox, cancellationToken) ?? throw DockerFailures.NotRunning();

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
    /// The handle's container, or null when it is gone but its home volume is still here: the container of a stopped
    /// sandbox that something else removed, which is still a stopped sandbox. NotFound when both are gone.
    /// </summary>
    private async Task<ContainerReply?> FindOrStopped(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await Find(sandbox, cancellationToken) is { } container)
        {
            return container;
        }

        return await FindVolume(sandbox, cancellationToken) is not null ? null : throw DockerFailures.FromStatus(404, null);
    }

    /// <summary>The handle's home volume, or null when it is gone. One whose space or group differ from the handle's is refused.</summary>
    private async Task<VolumeReply?> FindVolume(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (await engine.InspectVolume(sandbox.ProviderSandboxId, cancellationToken) is not { } volume)
        {
            return null;
        }

        if (!Matches(volume.Labels, sandbox))
        {
            logger.LogWarning("Refused sandbox volume {Volume}: its labels do not match the handle for space {SpaceId}", sandbox.ProviderSandboxId, sandbox.SpaceId);
            throw DockerFailures.HandleMismatch();
        }

        return volume;
    }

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
        if (await FindVolume(sandbox, cancellationToken) is null)
        {
            return;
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
