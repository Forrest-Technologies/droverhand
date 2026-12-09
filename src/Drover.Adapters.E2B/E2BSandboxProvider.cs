namespace Drover.Adapters.E2B;

/// <summary>
/// Sandboxes at E2B, through Drover's own client for E2B's published REST API and in-sandbox daemon. Every operation on
/// an existing sandbox first reads the provider's record and refuses unless its <see cref="SandboxMetadata.Space"/>
/// and <see cref="SandboxMetadata.Group"/> metadata match the handle: the control plane needs only the API key and an
/// id, so this check, not the access token, is what keeps one group's handle off another group's sandbox there.
/// </summary>
public sealed partial class E2BSandboxProvider(
    IHttpClientFactory httpClients,
    IOptions<E2BOptions> options,
    TimeProvider time,
    ILogger<E2BSandboxProvider> logger) : ISandboxProvider
{
    #region Private Fields

    public const string ProviderKind = "e2b";

    /// <summary>
    /// Each E2B sandbox is its own virtual machine. Registration reads this before any provider object exists, and
    /// <see cref="Capabilities"/> says the same.
    /// </summary>
    public const bool HardBoundary = true;

    public const string ApiClientName = "drover-e2b-api";

    public const string EnvdClientName = "drover-e2b-envd";

    private static readonly Version verifiedEnvdVersion = new(0, 10, 2);

    private readonly ControlPlaneClient api = new(httpClients, options.Value, logger);

    private readonly EnvdClient envd = new(httpClients, options.Value, time, logger);

    private readonly CheckedRecords checkedRecords = new(time);

    private readonly HashSet<string> warnedDaemonVersions = [];

    private readonly object daemonVersionGate = new();

    /// <summary>
    /// A screen whenever a desktop template is configured, and every network setting. Pausing keeps running programs:
    /// E2B snapshots the sandbox's memory. When that snapshot cannot be used it resumes from disk and the programs are
    /// lost, so this is the general answer, not a promise for every resume.
    /// </summary>
    private readonly SandboxCapabilities capabilities = new()
    {
        Desktop = !string.IsNullOrEmpty(options.Value.DesktopTemplate),
        Networks = new HashSet<NetworkAccess> { NetworkAccess.Off, NetworkAccess.Allowlist, NetworkAccess.Open },
        PauseKeepsProcesses = true,
        PausesOnItsOwn = true,
        HardBoundary = HardBoundary,
        CpuAtCreate = true,
        MemoryAtCreate = false,
    };

    #endregion

    #region Properties

    public string Kind => ProviderKind;

    public SandboxCapabilities Capabilities => capabilities;

    #endregion

    #region Interface Implementations

    public async Task<SandboxHandle> Create(SandboxSpec spec, CancellationToken cancellationToken)
    {
        if (spec.Desktop && !capabilities.Desktop)
        {
            throw NoDesktop();
        }

        // Memory is fixed when a template is built, and creation has no field for it.
        if (spec.MemoryMb is not null)
        {
            throw new SandboxProviderException(
                SandboxFailure.NotSupported,
                "E2B sets a sandbox's memory in the template, not when the sandbox is made, so a memory size cannot be asked for.");
        }

        var template = spec.Image ?? (spec.Desktop ? options.Value.DesktopTemplate : options.Value.Template);
        var request = new NewSandboxRequest(
            template,
            Seconds(spec.IdleTimeout),
            AutoPause: true,
            AutoPauseMemory: true,
            Metadata(spec.SpaceId, spec.SharingGroupId),
            spec.Environment.Count > 0 ? spec.Environment : null,
            NetworkRules.ForCreate(spec.Network),
            spec.Cpu);

        var created = await CreateFrom(template, request, spec.IdempotencyKey.ToString("D"), cancellationToken);

        if (!IsSandboxId(created.SandboxId))
        {
            logger.LogWarning(
                "The provider answered a creation with an id of length {Length} DroverHand does not read; nothing can be cleaned up by that id",
                created.SandboxId?.Length ?? 0);
            throw FailureMapping.Malformed();
        }

        if (string.IsNullOrEmpty(created.EnvdAccessToken))
        {
            logger.LogWarning("Sandbox {SandboxId} came without an access token and is killed", created.SandboxId);
            await api.Kill(created.SandboxId, CancellationToken.None);
            throw FailureMapping.Malformed();
        }

        WarnIfDaemonIsOlder(created);

        logger.LogInformation("Created sandbox {SandboxId} for sharing group {SharingGroupId}", created.SandboxId, spec.SharingGroupId);

        return new SandboxHandle(created.SandboxId, spec.SpaceId, spec.SharingGroupId, created.EnvdAccessToken);
    }

    public async Task<SandboxInfo> Describe(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        return await ForgetWhenFails(sandbox, async () =>
        {
            var detail = await Find(sandbox, cancellationToken);

            if (detail is null)
            {
                checkedRecords.Forget(sandbox.ProviderSandboxId);
                return new SandboxInfo(ProviderSandboxState.Gone, new Dictionary<string, string>(), null);
            }

            var state = StateOf(detail);

            if (state != ProviderSandboxState.Running)
            {
                checkedRecords.Forget(sandbox.ProviderSandboxId);
            }

            return new SandboxInfo(
                state,
                detail.Metadata ?? new Dictionary<string, string>(),
                ProtoTime.Parse(detail.EndAt));
        });
    }

    public async Task KeepAlive(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken)
    {
        await ForgetWhenFails(sandbox, async () =>
        {
            await Check(sandbox, cancellationToken);
            await api.SetTimeout(sandbox.ProviderSandboxId, Seconds(idle), cancellationToken);
        });
    }

    public async Task Pause(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        try
        {
            if ((await Check(sandbox, cancellationToken)).State == ProviderSandboxState.Running)
            {
                try
                {
                    await api.Pause(sandbox.ProviderSandboxId, cancellationToken);
                }
                catch (SandboxProviderException failure) when (failure.Failure is SandboxFailure.Conflict)
                {
                    // A pause that lost a race is a success when the record now says paused.
                    checkedRecords.Forget(sandbox.ProviderSandboxId);

                    if ((await Check(sandbox, cancellationToken)).State != ProviderSandboxState.Paused)
                    {
                        throw;
                    }
                }
            }
        }
        finally
        {
            checkedRecords.Forget(sandbox.ProviderSandboxId);
        }
    }

    public async Task<SandboxHandle> Resume(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken)
    {
        try
        {
            var checkedRecord = await Check(sandbox, cancellationToken);

            var resumed = await api.Connect(sandbox.ProviderSandboxId, Seconds(idle), cancellationToken);
            WarnIfDaemonIsOlder(resumed.Sandbox);
            checkedRecords.UpdateState(
                sandbox,
                ProviderSandboxState.Running,
                checkedRecord.InvalidationSequence);

            return sandbox with
            {
                AccessToken = string.IsNullOrEmpty(resumed.Sandbox.EnvdAccessToken)
                    ? sandbox.AccessToken
                    : resumed.Sandbox.EnvdAccessToken,
                WasPaused = resumed.WasPaused,
            };
        }
        catch
        {
            checkedRecords.Forget(sandbox.ProviderSandboxId);
            throw;
        }
    }

    public async Task Destroy(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        try
        {
            if (await Find(sandbox, cancellationToken) is not null)
            {
                await api.Kill(sandbox.ProviderSandboxId, cancellationToken);
                logger.LogInformation("Destroyed sandbox {SandboxId}", sandbox.ProviderSandboxId);
            }
        }
        finally
        {
            checkedRecords.Forget(sandbox.ProviderSandboxId);
        }
    }

    public async IAsyncEnumerable<CommandOutput> Run(
        SandboxHandle sandbox,
        CommandRequest command,
        [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        var completed = false;

        try
        {
            await CheckRunning(sandbox, cancellationToken);

            await foreach (var output in envd.Start(sandbox, command, cancellationToken))
            {
                yield return output;
            }

            completed = true;
        }
        finally
        {
            if (!completed)
            {
                checkedRecords.Forget(sandbox.ProviderSandboxId);
            }
        }
    }

    public async Task<Stream> ReadFile(SandboxHandle sandbox, string path, CancellationToken cancellationToken)
    {
        return await ForgetWhenFails(sandbox, async () =>
        {
            await CheckRunning(sandbox, cancellationToken);
            var stream = await envd.ReadFile(sandbox, path, cancellationToken);
            return new FailureObservedStream(
                stream,
                () => checkedRecords.Forget(sandbox.ProviderSandboxId));
        });
    }

    public async Task WriteFile(SandboxHandle sandbox, string path, Stream content, CancellationToken cancellationToken)
    {
        await ForgetWhenFails(sandbox, async () =>
        {
            await CheckRunning(sandbox, cancellationToken);
            await envd.WriteFile(sandbox, path, content, cancellationToken);
        });
    }

    public async Task<IReadOnlyList<SandboxEntry>> ListFiles(SandboxHandle sandbox, string path, CancellationToken cancellationToken)
    {
        return await ForgetWhenFails(sandbox, async () =>
        {
            await CheckRunning(sandbox, cancellationToken);
            return await envd.ListDir(sandbox, path, cancellationToken);
        });
    }

    public async Task SetNetworkPolicy(SandboxHandle sandbox, NetworkPolicy policy, CancellationToken cancellationToken)
    {
        var rules = NetworkRules.ForUpdate(policy);

        await ForgetWhenFails(sandbox, async () =>
        {
            await Check(sandbox, cancellationToken);
            await api.UpdateNetwork(sandbox.ProviderSandboxId, rules, cancellationToken);
        });
    }

    #endregion

    #region Metadata Check

    private async Task CheckRunning(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if ((await Check(sandbox, cancellationToken)).State != ProviderSandboxState.Running)
        {
            throw FailureMapping.Paused();
        }
    }

    private async Task<CheckedRecords.CheckedRecordLookup> Check(
        SandboxHandle sandbox,
        CancellationToken cancellationToken)
    {
        var cached = checkedRecords.Get(sandbox);

        if (cached.State is not null)
        {
            return cached;
        }

        var detail = await Find(sandbox, cancellationToken)
            ?? throw FailureMapping.NotFoundBeforeOperation();
        var state = StateOf(detail);
        checkedRecords.Store(sandbox, state, cached.InvalidationSequence);

        return cached with { State = state };
    }

    /// <summary>
    /// The provider's record of the handle's sandbox, or null when it is gone. An id that is not E2B's shape is
    /// refused before it reaches a URL, because the id becomes part of the daemon's host name.
    /// </summary>
    private async Task<SandboxDetailReply?> Find(SandboxHandle sandbox, CancellationToken cancellationToken)
    {
        if (!IsSandboxId(sandbox.ProviderSandboxId))
        {
            throw FailureMapping.HandleMismatch();
        }

        var detail = await api.Get(sandbox.ProviderSandboxId, cancellationToken);

        if (detail is not null && !Matches(detail, sandbox))
        {
            logger.LogWarning(
                "Refused sandbox {SandboxId}: the provider's metadata does not match the handle for space {SpaceId}",
                sandbox.ProviderSandboxId,
                sandbox.SpaceId);
            throw FailureMapping.HandleMismatch();
        }

        return detail;
    }

    private static bool Matches(SandboxDetailReply detail, SandboxHandle sandbox) =>
        detail.SandboxId == sandbox.ProviderSandboxId
        && detail.Metadata is { } metadata
        && metadata.GetValueOrDefault(SandboxMetadata.Space) == sandbox.SpaceId.ToString("D")
        && metadata.GetValueOrDefault(SandboxMetadata.Group) == sandbox.SharingGroupId.ToString("D");

    private static Dictionary<string, string> Metadata(Guid spaceId, Guid sharingGroupId) =>
        new() { [SandboxMetadata.Space] = spaceId.ToString("D"), [SandboxMetadata.Group] = sharingGroupId.ToString("D") };

    #endregion

    #region Private Methods

    private async Task ForgetWhenFails(SandboxHandle sandbox, Func<Task> operation)
    {
        try
        {
            await operation();
        }
        catch
        {
            checkedRecords.Forget(sandbox.ProviderSandboxId);
            throw;
        }
    }

    private async Task<T> ForgetWhenFails<T>(SandboxHandle sandbox, Func<Task<T>> operation)
    {
        try
        {
            return await operation();
        }
        catch
        {
            checkedRecords.Forget(sandbox.ProviderSandboxId);
            throw;
        }
    }

    private void WarnIfDaemonIsOlder(SandboxReply sandbox)
    {
        if (sandbox.EnvdVersion is null
            || !Version.TryParse(sandbox.EnvdVersion, out var version)
            || version >= verifiedEnvdVersion)
        {
            return;
        }

        lock (daemonVersionGate)
        {
            if (!warnedDaemonVersions.Add(sandbox.SandboxId))
            {
                return;
            }
        }

        logger.LogWarning(
            "Sandbox {SandboxId} uses daemon {DaemonVersion}, older than verified version {VerifiedVersion}",
            sandbox.SandboxId,
            sandbox.EnvdVersion,
            verifiedEnvdVersion);
    }

    private ProviderSandboxState StateOf(SandboxDetailReply detail)
    {
        if (detail.State == "paused")
        {
            return ProviderSandboxState.Paused;
        }

        if (detail.State == "running")
        {
            return ProviderSandboxState.Running;
        }

        logger.LogDebug("The provider reported sandbox state {State}", detail.State);
        return ProviderSandboxState.Running;
    }

    /// <summary>A creation the provider answers with "not found" names a template the operator's account does not have.</summary>
    private async Task<SandboxReply> CreateFrom(
        string template,
        NewSandboxRequest request,
        string idempotencyKey,
        CancellationToken cancellationToken)
    {
        try
        {
            return await api.Create(request, idempotencyKey, cancellationToken);
        }
        catch (SandboxProviderException failure) when (failure.Failure == SandboxFailure.NotFound)
        {
            throw MissingTemplate(template);
        }
    }

    private static SandboxProviderException MissingTemplate(string template) =>
        new(
            SandboxFailure.NotSupported,
            template == E2BOptions.SmallDesktopTemplate
                ? $"The sandbox account has no template named {template}. Build it once with scripts/e2b-build-desktop-template.py, or set the desktop template to {E2BOptions.LargeDesktopTemplate} to use the larger, costlier machine."
                : $"The sandbox account has no template named {template}. Check the template names in the server's sandbox settings.");

    private static SandboxProviderException NoDesktop() =>
        new(SandboxFailure.NotSupported, "No desktop template is set, so this server cannot make a sandbox with a screen.");

    /// <summary>E2B's time-to-live is whole seconds, at least one.</summary>
    private static int Seconds(TimeSpan duration) =>
        (int)Math.Clamp(Math.Ceiling(duration.TotalSeconds), 1, int.MaxValue);

    /// <summary>E2B ids are lowercase letters and digits. The daemon's host label is <c>49983-{id}</c>, at most 63 characters.</summary>
    private static bool IsSandboxId(string? id) => id is not null && SandboxId().IsMatch(id);

    [GeneratedRegex("^[a-z0-9][a-z0-9-]{0,56}$")]
    private static partial Regex SandboxId();

    #endregion
}
