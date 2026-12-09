namespace Drover.Adapters.Conformance.Sandboxes;

/// <summary>
/// The suite every <see cref="ISandboxProvider"/> must pass. The scenarios are data, so one suite serves the offline
/// run, where an adapter's test class uses a plain theory, and the live run, where it marks the same theory explicit:
/// an inherited fact cannot be made explicit, and pull request CI does not filter by trait.
/// A new behavior every adapter must have is added here first.
/// </summary>
public abstract class SandboxProviderConformance
{
    #region Private Fields

    /// <summary>Several lines of output, a pause between them so they arrive as separate pieces, stderr, and a failure.</summary>
    public const string StreamingCommand = "for i in 1 2 3; do echo line$i; sleep 0.3; done; echo oops >&2; exit 3";

    /// <summary>Exits 0 once something answers on the public internet. curl is in every adapter's default image.</summary>
    public const string ReachOutCommand = "curl -sS -m 5 -o /dev/null https://example.com";

    /// <summary>Exits 1 when no sleep process is left, which is how a scenario sees that a command was killed.</summary>
    public const string NoSleepLeftCommand = "pgrep -x sleep";

    /// <summary>A NUL and bytes that are not UTF-8, so a text round trip would fail.</summary>
    public static readonly byte[] FileContent = [0x68, 0x65, 0x6c, 0x6c, 0x6f, 0x00, 0xff, 0x01];

    public static readonly CommandRequest LongSleep = new() { Program = "/bin/sleep", Arguments = ["30"] };

    /// <summary>Text, a NUL, and a byte that is not UTF-8, written to a command's standard input.</summary>
    public static readonly byte[] InputContent = [0x68, 0x69, 0x00, 0xff];

    /// <summary>The value the environment scenario sets and reads back. Fixed, so a recorded answer can hold it.</summary>
    public const string ProbeValue = "drover-probe-7f3a";

    /// <summary>The address cloud machines answer metadata on. Every open network denies it.</summary>
    public const string PrivateAddressCommand = "curl -sS -m 5 -o /dev/null http://169.254.169.254/";

    /// <summary>A public IPv6 address, as a literal so no lookup is involved.</summary>
    public const string ReachIpv6Command = "curl -6 -sS -m 5 -o /dev/null https://[2606:4700:4700::1111]/";

    /// <summary>A public host that is not <c>example.com</c>, for the allowlist scenario.</summary>
    public const string ReachUnlistedCommand = "curl -sS -m 5 -o /dev/null https://example.org";

    /// <summary>
    /// Prints how many cores the sandbox can use: what <c>nproc</c> says, lowered to the processor-time quota where the
    /// sandbox is a container that shares the host's cores (<c>nproc</c> counts those, not the quota).
    /// </summary>
    public const string CoresCommand =
        "n=$(nproc); if [ -r /sys/fs/cgroup/cpu.max ]; then read q p < /sys/fs/cgroup/cpu.max; " +
        "if [ \"$q\" != max ] && [ \"${p:-0}\" -gt 0 ]; then c=$(( (q + p - 1) / p )); [ \"$c\" -lt \"$n\" ] && n=$c; fi; fi; echo $n";

    /// <summary>Prints the memory the sandbox may use in bytes: the memory limit when there is one, else what the kernel reports.</summary>
    public const string MemoryBytesCommand =
        "m=max; [ -r /sys/fs/cgroup/memory.max ] && m=$(cat /sys/fs/cgroup/memory.max); " +
        "if [ \"$m\" = max ]; then m=$(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) * 1024 )); fi; echo $m";

    /// <summary>Every program the desktop scripts call. <c>command -v</c> fails when any one is missing.</summary>
    public const string DesktopToolsCommand = "command -v Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep";

    private const long Megabyte = 1024 * 1024;

    /// <summary>Every scenario, in the order they run. Declared before <see cref="Scenarios"/>, which copies it.</summary>
    private static readonly string[] all =
    [
        SandboxScenarios.CreatesWithMetadata,
        SandboxScenarios.KeepsAlive,
        SandboxScenarios.RunsACommand,
        SandboxScenarios.ExitsZero,
        SandboxScenarios.RoundTripsBinary,
        SandboxScenarios.ListsFiles,
        SandboxScenarios.DeniesNetwork,
        SandboxScenarios.PausesAndResumes,
        SandboxScenarios.RefusesAPausedSandbox,
        SandboxScenarios.PausesAPausedSandbox,
        SandboxScenarios.Destroys,
        SandboxScenarios.RefusesAnotherGroupsHandle,
        SandboxScenarios.RefusesAWrongToken,
        SandboxScenarios.KillsOnCancel,
        SandboxScenarios.StopsAtTheTimeLimit,
        SandboxScenarios.ReportsWhatItCanDo,
        SandboxScenarios.RefusesWhatItDoesNotClaim,
        SandboxScenarios.CreatesOncePerKey,
        SandboxScenarios.ResumeKeepsARunningSandbox,
        SandboxScenarios.ReportsAGoneSandbox,
        SandboxScenarios.PausesAtTheIdleTime,
        SandboxScenarios.PassesStdinEnvironmentAndFolder,
        SandboxScenarios.ReportsAMissingPath,
        SandboxScenarios.ResolvesRelativePathsUnderHome,
        SandboxScenarios.AllowsOnlyListedHosts,
        SandboxScenarios.OpenDeniesPrivateRanges,
        SandboxScenarios.ClosesIpv6WithIpv4,
        SandboxScenarios.HasTheDesktopTools,
        SandboxScenarios.CreatesWithTheAskedCpu,
        SandboxScenarios.CreatesWithTheAskedMemory,
    ];

    #endregion

    #region Properties

    /// <summary>Every scenario: the list for an adapter that claims everything.</summary>
    public static TheoryData<string> Scenarios { get; } = [.. all];

    private static CancellationToken Cancellation => TestContext.Current.CancellationToken;

    #endregion

    #region Public Methods

    /// <summary>
    /// The scenarios an adapter with these abilities is asked. A scenario that needs an ability is listed only when it
    /// is claimed; <see cref="SandboxScenarios.RefusesWhatItDoesNotClaim"/> is always listed and checks the rest.
    /// </summary>
    public static TheoryData<string> ScenariosFor(SandboxCapabilities capabilities) => [.. ScenarioNamesFor(capabilities)];

    /// <summary>The names <see cref="ScenariosFor"/> lists, for an adapter's test class that builds its own list from them.</summary>
    public static IReadOnlyList<string> ScenarioNamesFor(SandboxCapabilities capabilities) =>
        [.. all.Where(scenario => IsClaimed(scenario, capabilities))];

    #endregion

    #region Claimed Scenarios

    private static bool IsClaimed(string scenario, SandboxCapabilities capabilities) =>
        scenario switch
        {
            SandboxScenarios.AllowsOnlyListedHosts => capabilities.Networks.Contains(NetworkAccess.Allowlist),
            SandboxScenarios.OpenDeniesPrivateRanges => capabilities.Networks.Contains(NetworkAccess.Open),
            SandboxScenarios.HasTheDesktopTools => capabilities.Desktop,
            SandboxScenarios.CreatesWithTheAskedCpu => capabilities.CpuAtCreate,
            SandboxScenarios.CreatesWithTheAskedMemory => capabilities.MemoryAtCreate,
            SandboxScenarios.KeepsAlive => capabilities.PausesOnItsOwn,
            SandboxScenarios.PausesAtTheIdleTime => capabilities.PausesOnItsOwn,
            _ => true,
        };

    #endregion

    #region Adapter Hooks

    protected abstract SandboxUnderTest Start(string scenario);

    #endregion

    #region Scenario Runner

    protected Task RunScenario(string scenario)
    {
        var subject = Start(scenario);

        return scenario switch
        {
            SandboxScenarios.CreatesWithMetadata => CreatesWithMetadata(subject),
            SandboxScenarios.KeepsAlive => KeepsAlive(subject),
            SandboxScenarios.RunsACommand => RunsACommand(subject),
            SandboxScenarios.ExitsZero => ExitsZero(subject),
            SandboxScenarios.RoundTripsBinary => RoundTripsBinary(subject),
            SandboxScenarios.ListsFiles => ListsFiles(subject),
            SandboxScenarios.DeniesNetwork => DeniesNetwork(subject),
            SandboxScenarios.PausesAndResumes => PausesAndResumes(subject),
            SandboxScenarios.RefusesAPausedSandbox => RefusesAPausedSandbox(subject),
            SandboxScenarios.PausesAPausedSandbox => PausesAPausedSandbox(subject),
            SandboxScenarios.Destroys => Destroys(subject),
            SandboxScenarios.RefusesAnotherGroupsHandle => RefusesAnotherGroupsHandle(subject),
            SandboxScenarios.RefusesAWrongToken => RefusesAWrongToken(subject),
            SandboxScenarios.KillsOnCancel => KillsOnCancel(subject),
            SandboxScenarios.StopsAtTheTimeLimit => StopsAtTheTimeLimit(subject),
            SandboxScenarios.ReportsWhatItCanDo => ReportsWhatItCanDo(subject, Start(scenario)),
            SandboxScenarios.RefusesWhatItDoesNotClaim => RefusesWhatItDoesNotClaim(subject),
            SandboxScenarios.CreatesOncePerKey => CreatesOncePerKey(subject),
            SandboxScenarios.ResumeKeepsARunningSandbox => ResumeKeepsARunningSandbox(subject),
            SandboxScenarios.ReportsAGoneSandbox => ReportsAGoneSandbox(subject),
            SandboxScenarios.PausesAtTheIdleTime => PausesAtTheIdleTime(subject),
            SandboxScenarios.PassesStdinEnvironmentAndFolder => PassesStdinEnvironmentAndFolder(subject),
            SandboxScenarios.ReportsAMissingPath => ReportsAMissingPath(subject),
            SandboxScenarios.ResolvesRelativePathsUnderHome => ResolvesRelativePathsUnderHome(subject),
            SandboxScenarios.AllowsOnlyListedHosts => AllowsOnlyListedHosts(subject),
            SandboxScenarios.OpenDeniesPrivateRanges => OpenDeniesPrivateRanges(subject),
            SandboxScenarios.ClosesIpv6WithIpv4 => ClosesIpv6WithIpv4(subject),
            SandboxScenarios.HasTheDesktopTools => HasTheDesktopTools(subject),
            SandboxScenarios.CreatesWithTheAskedCpu => CreatesWithTheAskedCpu(subject),
            SandboxScenarios.CreatesWithTheAskedMemory => CreatesWithTheAskedMemory(subject),
            _ => throw new ArgumentOutOfRangeException(nameof(scenario), scenario, "No such sandbox scenario."),
        };
    }

    #endregion

    #region Lifecycle

    private static async Task CreatesWithMetadata(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        handle.ProviderSandboxId.Should().NotBeNullOrWhiteSpace();
        handle.AccessToken.Should().NotBeNullOrWhiteSpace();
        handle.SpaceId.Should().Be(subject.Spec.SpaceId);
        handle.SharingGroupId.Should().Be(subject.Spec.SharingGroupId);
        handle.ToString().Should().NotContain(handle.AccessToken, "a printed handle must never show the token");

        var info = await subject.Provider.Describe(handle, Cancellation);

        info.State.Should().Be(ProviderSandboxState.Running);
        info.Metadata.Should().Contain(SandboxMetadata.Space, subject.Spec.SpaceId.ToString("D"));
        info.Metadata.Should().Contain(SandboxMetadata.Group, subject.Spec.SharingGroupId.ToString("D"));
        ShouldBeDroverTypes(handle, info);
    }

    private static async Task KeepsAlive(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var before = await subject.Provider.Describe(handle, Cancellation);

        await subject.Provider.KeepAlive(handle, subject.Spec.IdleTimeout + TimeSpan.FromMinutes(1), Cancellation);
        var after = await subject.Provider.Describe(handle, Cancellation);

        before.EndsAt.Should().NotBeNull();
        after.EndsAt.Should().BeAfter(before.EndsAt!.Value);
    }

    private static async Task PausesAndResumes(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var path = $"{subject.WorkFolder}/data.bin";
        await subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation);

        await subject.Provider.Pause(handle, Cancellation);
        var paused = await subject.Provider.Describe(handle, Cancellation);
        var resumed = await subject.Provider.Resume(handle, subject.Spec.IdleTimeout, Cancellation);

        paused.State.Should().Be(ProviderSandboxState.Paused);
        resumed.ProviderSandboxId.Should().Be(handle.ProviderSandboxId);
        (await ReadAll(subject, resumed, path)).Should().Equal(FileContent, "a file written before the pause survives it");
    }

    private static async Task RefusesAPausedSandbox(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var path = $"{subject.WorkFolder}/data.bin";
        await subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation);
        await subject.Provider.Pause(handle, Cancellation);

        Func<Task>[] operations =
        [
            () => RunToEnd(subject, handle, CommandRequest.Shell("true")),
            () => subject.Provider.ReadFile(handle, path, Cancellation),
            () => subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation),
            () => subject.Provider.ListFiles(handle, subject.WorkFolder, Cancellation),
        ];

        foreach (var operation in operations)
        {
            var failure = (await operation.Should().ThrowAsync<SandboxProviderException>()).Which;
            failure.Failure.Should().Be(SandboxFailure.NotRunning);
        }

        (await subject.Provider.Describe(handle, Cancellation)).State.Should().Be(ProviderSandboxState.Paused);
        var resumed = await subject.Provider.Resume(handle, subject.Spec.IdleTimeout, Cancellation);

        (await ReadAll(subject, resumed, path)).Should().Equal(FileContent, "a file written before the pause survives it");
    }

    private static async Task PausesAPausedSandbox(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        await subject.Provider.Pause(handle, Cancellation);
        await subject.Provider.Pause(handle, Cancellation);

        (await subject.Provider.Describe(handle, Cancellation)).State.Should().Be(ProviderSandboxState.Paused);
    }

    private static async Task Destroys(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        await subject.Provider.Destroy(handle, Cancellation);
        var info = await subject.Provider.Describe(handle, Cancellation);
        await subject.Provider.Destroy(handle, Cancellation);

        info.State.Should().Be(ProviderSandboxState.Gone);
    }

    private static async Task CreatesOncePerKey(SandboxUnderTest subject)
    {
        var first = await Create(subject);
        var second = await Create(subject);

        second.ProviderSandboxId.Should().Be(first.ProviderSandboxId, "a retried creation with the same key makes one sandbox");
        (await subject.Provider.Describe(first, Cancellation)).State.Should().Be(ProviderSandboxState.Running);

        await subject.Provider.Destroy(first, Cancellation);

        (await subject.Provider.Describe(second, Cancellation)).State.Should().Be(ProviderSandboxState.Gone, "there was only one to destroy");
    }

    private static async Task ResumeKeepsARunningSandbox(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var path = $"{subject.WorkFolder}/data.bin";
        await subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation);
        var before = await subject.Provider.Describe(handle, Cancellation);

        var resumed = await subject.Provider.Resume(handle, subject.Spec.IdleTimeout + TimeSpan.FromMinutes(1), Cancellation);
        var after = await subject.Provider.Describe(resumed, Cancellation);

        resumed.ProviderSandboxId.Should().Be(handle.ProviderSandboxId);
        after.State.Should().Be(ProviderSandboxState.Running);

        // Only a provider with its own idle timer holds a deadline. For the others Drover's row holds it.
        if (subject.Provider.Capabilities.PausesOnItsOwn)
        {
            before.EndsAt.Should().NotBeNull();
            after.EndsAt.Should().BeAfter(before.EndsAt!.Value, "resuming a running sandbox keeps it longer");
        }

        (await ReadAll(subject, resumed, path)).Should().Equal(FileContent, "resuming a running sandbox leaves it as it was");
    }

    private static async Task ReportsAGoneSandbox(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var path = $"{subject.WorkFolder}/data.bin";
        await subject.Provider.Destroy(handle, Cancellation);

        Func<Task>[] operations =
        [
            () => subject.Provider.KeepAlive(handle, subject.Spec.IdleTimeout, Cancellation),
            () => subject.Provider.Pause(handle, Cancellation),
            () => subject.Provider.Resume(handle, subject.Spec.IdleTimeout, Cancellation),
            () => RunToEnd(subject, handle, CommandRequest.Shell("true")),
            () => subject.Provider.ReadFile(handle, path, Cancellation),
            () => subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation),
            () => subject.Provider.ListFiles(handle, subject.WorkFolder, Cancellation),
            () => subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Off, []), Cancellation),
        ];

        foreach (var operation in operations)
        {
            var failure = (await operation.Should().ThrowAsync<SandboxProviderException>()).Which;
            failure.Failure.Should().Be(SandboxFailure.NotFound);
            failure.Message.Should().NotContain(handle.AccessToken);
        }

        (await subject.Provider.Describe(handle, Cancellation)).State.Should().Be(ProviderSandboxState.Gone);
    }

    private static async Task PausesAtTheIdleTime(SandboxUnderTest subject)
    {
        var handle = await subject.Provider.Create(subject.Spec with { IdleTimeout = TimeSpan.FromSeconds(10) }, Cancellation);
        var path = $"{subject.WorkFolder}/data.bin";
        await subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation);

        await subject.Wait(TimeSpan.FromSeconds(25));
        var idle = await subject.Provider.Describe(handle, Cancellation);
        var resumed = await subject.Provider.Resume(handle, subject.Spec.IdleTimeout, Cancellation);

        idle.State.Should().Be(ProviderSandboxState.Paused, "the provider pauses a sandbox on its own at the idle time");
        (await ReadAll(subject, resumed, path)).Should().Equal(FileContent, "a pause at the idle time keeps the files");
    }

    #endregion

    #region Commands

    private static async Task RunsACommand(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        var outputs = await RunToEnd(subject, handle, CommandRequest.Shell(StreamingCommand));

        outputs[0].Should().BeOfType<CommandStarted>().Which.Pid.Should().BePositive();
        outputs.OfType<CommandStdout>().Should().HaveCountGreaterThan(1, "output streams as it is written");
        Text(outputs.OfType<CommandStdout>().Select(output => output.Data)).Should().Be("line1\nline2\nline3\n");
        Text(outputs.OfType<CommandStderr>().Select(output => output.Data)).Should().Be("oops\n");
        outputs[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(3);
        outputs.Take(outputs.Count - 1).Should().NotContain(output => output is CommandExited);
        ShouldBeDroverTypes([.. outputs]);
    }

    private static async Task ExitsZero(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        var outputs = await RunToEnd(subject, handle, CommandRequest.Shell("true"));

        outputs[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
    }

    private static async Task PassesStdinEnvironmentAndFolder(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        await subject.Provider.WriteFile(handle, $"{subject.WorkFolder}/data.bin", new MemoryStream(FileContent), Cancellation);

        var echoed = await RunToEnd(subject, handle, new CommandRequest { Program = "/bin/cat", StandardInput = InputContent });
        var printed = await RunToEnd(subject, handle, new CommandRequest
        {
            Program = "/usr/bin/printenv",
            Arguments = ["DROVER_PROBE"],
            Environment = new Dictionary<string, string> { ["DROVER_PROBE"] = ProbeValue },
        });
        var folder = await RunToEnd(subject, handle, new CommandRequest { Program = "/bin/pwd", WorkingDirectory = subject.WorkFolder });

        Bytes(echoed.OfType<CommandStdout>().Select(output => output.Data)).Should().Equal(InputContent, "standard input reaches the program byte for byte");
        Text(printed.OfType<CommandStdout>().Select(output => output.Data)).Should().Be($"{ProbeValue}\n");
        Text(folder.OfType<CommandStdout>().Select(output => output.Data)).Should().Be($"{subject.WorkFolder}\n");

        foreach (var outputs in new[] { echoed, printed, folder })
        {
            outputs[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
        }
    }

    private static async Task KillsOnCancel(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(Cancellation);

        var running = async () =>
        {
            await foreach (var output in subject.Provider.Run(handle, LongSleep, cancel.Token))
            {
                if (output is CommandStarted)
                {
                    await cancel.CancelAsync();
                }
            }
        };

        await running.Should().ThrowAsync<OperationCanceledException>();
        await ShouldHaveNoSleepLeft(subject, handle);
    }

    private static async Task StopsAtTheTimeLimit(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        var running = () => RunToEnd(subject, handle, LongSleep with { Timeout = TimeSpan.FromSeconds(2) });

        (await running.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.TimedOut);
        await ShouldHaveNoSleepLeft(subject, handle);
    }

    #endregion

    #region Files

    private static async Task RoundTripsBinary(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var path = $"{subject.WorkFolder}/data.bin";

        await subject.Provider.WriteFile(handle, path, new MemoryStream(FileContent), Cancellation);

        (await ReadAll(subject, handle, path)).Should().Equal(FileContent);
    }

    private static async Task ListsFiles(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        await subject.Provider.WriteFile(handle, $"{subject.WorkFolder}/data.bin", new MemoryStream(FileContent), Cancellation);

        var entries = await subject.Provider.ListFiles(handle, subject.WorkFolder, Cancellation);

        var entry = entries.Should().ContainSingle().Which;
        entry.Name.Should().Be("data.bin");
        entry.Path.Should().EndWith("/data.bin");
        entry.Kind.Should().Be(SandboxEntryKind.File);
        entry.Size.Should().Be(FileContent.Length);
        entry.ModifiedAt.Should().NotBeNull();
        ShouldBeDroverTypes([.. entries]);
    }

    private static async Task ReportsAMissingPath(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var absent = $"{subject.WorkFolder}/absent";

        Func<Task>[] operations =
        [
            () => subject.Provider.ReadFile(handle, absent, Cancellation),
            () => subject.Provider.ListFiles(handle, absent, Cancellation),
        ];

        foreach (var operation in operations)
        {
            (await operation.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotFound);
        }
    }

    private static async Task ResolvesRelativePathsUnderHome(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        await subject.Provider.WriteFile(handle, "probe/rel.bin", new MemoryStream(FileContent), Cancellation);
        var read = await RunToEnd(subject, handle, CommandRequest.Shell("cat \"$HOME/probe/rel.bin\""));
        var entries = await subject.Provider.ListFiles(handle, "probe", Cancellation);

        Bytes(read.OfType<CommandStdout>().Select(output => output.Data)).Should().Equal(FileContent, "a relative path is under the user's home");
        read[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
        entries.Should().ContainSingle().Which.Name.Should().Be("rel.bin");
    }

    #endregion

    #region Network

    private static async Task DeniesNetwork(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var reach = CommandRequest.Shell(ReachOutCommand) with { Timeout = TimeSpan.FromSeconds(30) };

        var open = await RunToEnd(subject, handle, reach);
        await subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Off, []), Cancellation);
        var closed = await RunToEnd(subject, handle, reach);

        if (subject.Spec.Network.Access is not NetworkAccess.Off)
        {
            open[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0, "the network starts open");
        }

        closed[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().NotBe(0).And.NotBe(127);
    }

    private static async Task AllowsOnlyListedHosts(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        await subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Allowlist, ["example.com"]), Cancellation);
        var listed = await RunToEnd(subject, handle, Reach(ReachOutCommand));
        var unlisted = await RunToEnd(subject, handle, Reach(ReachUnlistedCommand));

        listed[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0, "a listed host is reachable");
        unlisted[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().NotBe(0).And.NotBe(127);
    }

    /// <summary>A refused or timed out connection is the pass: nothing needs to listen at the private address.</summary>
    private static async Task OpenDeniesPrivateRanges(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        await subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), Cancellation);
        var outside = await RunToEnd(subject, handle, Reach(ReachOutCommand));
        var inside = await RunToEnd(subject, handle, Reach(PrivateAddressCommand));

        outside[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0, "an open network reaches the internet");
        inside[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().NotBe(0).And.NotBe(127);
    }

    /// <summary>
    /// A literal IPv6 address, so no name lookup is involved. The refusal, the timeout and "no route" are all the pass.
    /// </summary>
    private static async Task ClosesIpv6WithIpv4(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var capabilities = subject.Provider.Capabilities;

        await subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Off, []), Cancellation);
        var closed = await RunToEnd(subject, handle, Reach(ReachIpv6Command));

        closed[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().NotBe(0).And.NotBe(127, "a closed network reaches nothing over IPv6");

        if (capabilities.Networks.Contains(NetworkAccess.Allowlist))
        {
            await subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Allowlist, ["example.com"]), Cancellation);
            var limited = await RunToEnd(subject, handle, Reach(ReachIpv6Command));

            limited[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().NotBe(0).And.NotBe(127, "a limited network reaches nothing over IPv6");
        }
    }

    private static CommandRequest Reach(string command) =>
        CommandRequest.Shell(command) with { Timeout = TimeSpan.FromSeconds(30) };

    #endregion

    #region Desktop

    private static async Task HasTheDesktopTools(SandboxUnderTest subject)
    {
        var desktop = subject.DesktopSpec
            ?? throw new InvalidOperationException("The desktop scenario is listed only for an adapter that claims a desktop.");
        desktop.Environment.Should().ContainKey("DISPLAY", "the engine sets the display in the desktop sandbox's environment");
        var handle = await subject.Provider.Create(desktop, Cancellation);

        var tools = await RunToEnd(subject, handle, CommandRequest.Shell(DesktopToolsCommand));
        var display = await RunToEnd(subject, handle, new CommandRequest { Program = "/usr/bin/printenv", Arguments = ["DISPLAY"] });

        tools[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0, "every program the desktop scripts call is installed");
        display[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
        Text(display.OfType<CommandStdout>().Select(output => output.Data)).Should().Be($"{desktop.Environment["DISPLAY"]}\n");
    }

    #endregion

    #region Size

    private static async Task CreatesWithTheAskedCpu(SandboxUnderTest subject)
    {
        var handle = await subject.Provider.Create(subject.Spec with { Cpu = 1 }, Cancellation);

        var cores = await RunToEnd(subject, handle, CommandRequest.Shell(CoresCommand));

        cores[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
        Text(cores.OfType<CommandStdout>().Select(output => output.Data)).Should().Be("1\n", "the sandbox was asked for one core");
    }

    private static async Task CreatesWithTheAskedMemory(SandboxUnderTest subject)
    {
        var handle = await subject.Provider.Create(subject.Spec with { MemoryMb = 1024 }, Cancellation);

        var memory = await RunToEnd(subject, handle, CommandRequest.Shell(MemoryBytesCommand));

        memory[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(0);
        var bytes = long.Parse(Text(memory.OfType<CommandStdout>().Select(output => output.Data)).Trim(), CultureInfo.InvariantCulture);
        bytes.Should().BeInRange(1024 * Megabyte * 95 / 100, 1024 * Megabyte * 105 / 100, "the sandbox was asked for 1 GB, within 5 percent");
    }

    #endregion

    #region Capabilities

    /// <summary>
    /// <paramref name="another"/> is a second provider wired the same way, as a restarted server would build it. The
    /// record is the same on two reads and from both, holds only settings DroverHand knows with <c>Off</c> among them,
    /// and agrees with the rig: a desktop spec is offered exactly when a desktop is claimed.
    /// </summary>
    private static Task ReportsWhatItCanDo(SandboxUnderTest subject, SandboxUnderTest another)
    {
        var first = subject.Provider.Capabilities;
        var second = subject.Provider.Capabilities;

        second.Should().BeEquivalentTo(first, "a provider's abilities are fixed while the server runs");
        another.Provider.Capabilities.Should().BeEquivalentTo(first, "the same configuration claims the same abilities");
        first.Networks.Should().Contain(NetworkAccess.Off, "every provider can close a sandbox's network");
        first.Networks.Should().OnlyContain(access => Enum.IsDefined(access), "a claim names a setting DroverHand knows");
        (subject.DesktopSpec is not null).Should().Be(first.Desktop, "the rig offers a screen exactly when the provider claims one");
        ShouldBeDroverTypes(first);
        return Task.CompletedTask;
    }

    /// <summary>
    /// For each ability the provider does not claim, the matching call is refused with
    /// <see cref="SandboxFailure.NotSupported"/> and changes nothing at the provider.
    /// </summary>
    private static async Task RefusesWhatItDoesNotClaim(SandboxUnderTest subject)
    {
        var claimed = subject.Provider.Capabilities;

        if (!claimed.Desktop)
        {
            var callsBefore = subject.Calls().Count;
            var create = () => subject.Provider.Create(subject.Spec with { Desktop = true }, Cancellation);

            (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
            subject.Calls().Skip(callsBefore).Should().BeEmpty("a sandbox with a screen the provider cannot make is not asked for");
        }

        if (!claimed.CpuAtCreate)
        {
            await RefuseASize(subject, subject.Spec with { Cpu = 1 }, "cores");
        }

        if (!claimed.MemoryAtCreate)
        {
            await RefuseASize(subject, subject.Spec with { MemoryMb = 1024 }, "memory");
        }

        List<NetworkAccess> unclaimed = [.. Enum.GetValues<NetworkAccess>().Where(access => !claimed.Networks.Contains(access))];

        if (unclaimed.Count == 0)
        {
            return;
        }

        var handle = await subject.Provider.Create(
            subject.Spec with { Desktop = false, Network = new NetworkPolicy(NetworkAccess.Off, []) },
            Cancellation);

        foreach (var access in unclaimed)
        {
            var callsBefore = subject.Calls().Count;
            var set = () => subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(access, ["example.com"]), Cancellation);

            (await set.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
            subject.Calls().Skip(callsBefore).Should().OnlyContain(
                call => !call.Changes,
                "a network setting the provider cannot enforce is refused before anything changes");
        }
    }

    private static async Task RefuseASize(SandboxUnderTest subject, SandboxSpec spec, string what)
    {
        var callsBefore = subject.Calls().Count;
        var create = () => subject.Provider.Create(spec, Cancellation);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        subject.Calls().Skip(callsBefore).Should().BeEmpty($"a sandbox with {what} the provider cannot set is not asked for");
    }

    #endregion

    #region Refusals

    private static async Task RefusesAnotherGroupsHandle(SandboxUnderTest subject)
    {
        var handle = await Create(subject);

        foreach (var foreign in new[]
        {
            handle with { SharingGroupId = Guid.NewGuid() },
            handle with { SpaceId = Guid.NewGuid() },
        })
        {
            var callsBefore = subject.Calls().Count;

            foreach (var operation in Operations(subject, foreign))
            {
                var failure = (await operation.Should().ThrowAsync<SandboxProviderException>()).Which;
                failure.Failure.Should().Be(SandboxFailure.HandleMismatch);
                failure.Message.Should().NotContain(handle.AccessToken);
            }

            subject.Calls().Skip(callsBefore).Should().OnlyContain(
                call => !call.Changes,
                "a refused handle may only read the provider's record, never change or enter the sandbox");
        }

        (await subject.Provider.Describe(handle, Cancellation)).State.Should().Be(ProviderSandboxState.Running);
    }

    private static async Task RefusesAWrongToken(SandboxUnderTest subject)
    {
        var handle = await Create(subject);
        var wrong = handle with { AccessToken = $"wrong-{Guid.NewGuid():N}" };

        Func<Task>[] operations =
        [
            () => subject.Provider.ListFiles(wrong, subject.WorkFolder, Cancellation),
            () => subject.Provider.ReadFile(wrong, $"{subject.WorkFolder}/data.bin", Cancellation),
        ];

        foreach (var operation in operations)
        {
            var failure = (await operation.Should().ThrowAsync<SandboxProviderException>()).Which;
            failure.Failure.Should().Be(SandboxFailure.Unauthorized);
            failure.Message.Should().NotContain(wrong.AccessToken).And.NotContain(handle.AccessToken);
            failure.ToString().Should().NotContain(wrong.AccessToken).And.NotContain(handle.AccessToken);
        }
    }

    /// <summary>Every operation that takes a handle.</summary>
    private static List<Func<Task>> Operations(SandboxUnderTest subject, SandboxHandle handle) =>
    [
        () => subject.Provider.Describe(handle, Cancellation),
        () => subject.Provider.KeepAlive(handle, subject.Spec.IdleTimeout, Cancellation),
        () => subject.Provider.Pause(handle, Cancellation),
        () => subject.Provider.Resume(handle, subject.Spec.IdleTimeout, Cancellation),
        () => subject.Provider.Destroy(handle, Cancellation),
        () => RunToEnd(subject, handle, CommandRequest.Shell("true")),
        () => subject.Provider.ReadFile(handle, $"{subject.WorkFolder}/data.bin", Cancellation),
        () => subject.Provider.WriteFile(handle, $"{subject.WorkFolder}/data.bin", new MemoryStream(FileContent), Cancellation),
        () => subject.Provider.ListFiles(handle, subject.WorkFolder, Cancellation),
        () => subject.Provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), Cancellation),
    ];

    #endregion

    #region Assertions

    private static Task<SandboxHandle> Create(SandboxUnderTest subject) =>
        subject.Provider.Create(subject.Spec, Cancellation);

    private static async Task<List<CommandOutput>> RunToEnd(SandboxUnderTest subject, SandboxHandle handle, CommandRequest command)
    {
        List<CommandOutput> outputs = [];

        await foreach (var output in subject.Provider.Run(handle, command, Cancellation))
        {
            outputs.Add(output);
        }

        return outputs;
    }

    private static async Task ShouldHaveNoSleepLeft(SandboxUnderTest subject, SandboxHandle handle)
    {
        var check = await RunToEnd(subject, handle, CommandRequest.Shell(NoSleepLeftCommand));

        check[^1].Should().BeOfType<CommandExited>().Which.ExitCode.Should().Be(1, "the abandoned command was killed");
    }

    private static async Task<byte[]> ReadAll(SandboxUnderTest subject, SandboxHandle handle, string path)
    {
        await using var content = await subject.Provider.ReadFile(handle, path, Cancellation);
        using var copy = new MemoryStream();
        await content.CopyToAsync(copy, Cancellation);

        return copy.ToArray();
    }

    private static byte[] Bytes(IEnumerable<ReadOnlyMemory<byte>> pieces) =>
        [.. pieces.SelectMany(piece => piece.ToArray())];

    private static string Text(IEnumerable<ReadOnlyMemory<byte>> pieces) =>
        string.Concat(pieces.Select(piece => Encoding.UTF8.GetString(piece.Span)));

    private static void ShouldBeDroverTypes(params object[] values) =>
        values.Should().OnlyContain(
            value => value.GetType().Assembly == typeof(ISandboxProvider).Assembly,
            "no vendor object may leave the adapter");

    #endregion
}
