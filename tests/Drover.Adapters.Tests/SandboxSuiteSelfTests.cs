namespace Drover.Adapters.Tests;

/// <summary>
/// The sandbox suite's refusal checks against a provider that claims only <see cref="NetworkAccess.Off"/> and no
/// desktop. E2B claims every network setting, so its run never reaches the network half of
/// <see cref="SandboxScenarios.RefusesWhatItDoesNotClaim"/>; this run does, and shows the check fails a provider that
/// changes something before it refuses.
/// </summary>
public sealed class SandboxSuiteSelfTests : SandboxProviderConformance
{
    #region Private Fields

    private bool changesBeforeRefusing;

    #endregion

    #region Properties

    public static TheoryData<string> Exercised { get; } =
        [SandboxScenarios.ReportsWhatItCanDo, SandboxScenarios.RefusesWhatItDoesNotClaim];

    #endregion

    #region Public Methods

    [Theory]
    [MemberData(nameof(Exercised))]
    public Task Passes_a_provider_that_claims_only_a_closed_network(string scenario) => RunScenario(scenario);

    [Fact]
    public async Task Fails_a_provider_that_changes_the_network_before_refusing()
    {
        changesBeforeRefusing = true;

        var run = () => RunScenario(SandboxScenarios.RefusesWhatItDoesNotClaim);

        (await run.Should().ThrowAsync<Exception>()).Which.Message.Should().Contain("refused before anything changes");
    }

    #endregion

    #region Adapter Hooks

    protected override SandboxUnderTest Start(string scenario)
    {
        var provider = new ClaimsOnlyOff(changesBeforeRefusing);
        var spec = new SandboxSpec
        {
            SpaceId = Guid.NewGuid(),
            SharingGroupId = Guid.NewGuid(),
            IdempotencyKey = Guid.NewGuid(),
            Network = new NetworkPolicy(NetworkAccess.Off, []),
        };

        return new SandboxUnderTest(provider, spec, null, "/home/user/probe", provider.Calls, _ => Task.CompletedTask);
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// Makes a handle and refuses every other call. Reading the record before a refusal is allowed; with
    /// <c>changesBeforeRefusing</c> it also applies rules first, which the suite must catch.
    /// </summary>
    private sealed class ClaimsOnlyOff(bool changesBeforeRefusing) : ISandboxProvider
    {
        #region Private Fields

        private readonly List<SandboxCall> calls = [];

        #endregion

        #region Properties

        public string Kind => "claims-only-off";

        public SandboxCapabilities Capabilities { get; } = new()
        {
            Desktop = false,
            Networks = new HashSet<NetworkAccess> { NetworkAccess.Off },
            PauseKeepsProcesses = false,
            PausesOnItsOwn = false,
            HardBoundary = false,
        };

        #endregion

        #region Public Methods

        public IReadOnlyList<SandboxCall> Calls() => [.. calls];

        #endregion

        #region Interface Implementations

        public Task<SandboxHandle> Create(SandboxSpec spec, CancellationToken cancellationToken)
        {
            if (spec.Desktop || spec.Cpu is not null || spec.MemoryMb is not null)
            {
                throw Refused();
            }

            calls.Add(new SandboxCall("create", Changes: true));

            return Task.FromResult(new SandboxHandle("selftest", spec.SpaceId, spec.SharingGroupId, "selftest-token"));
        }

        public Task SetNetworkPolicy(SandboxHandle sandbox, NetworkPolicy policy, CancellationToken cancellationToken)
        {
            calls.Add(new SandboxCall("read record", Changes: false));

            if (changesBeforeRefusing)
            {
                calls.Add(new SandboxCall("apply rules", Changes: true));
            }

            throw Capabilities.Networks.Contains(policy.Access)
                ? new SandboxProviderException(SandboxFailure.Rejected, "This test provider applies no rules.")
                : Refused();
        }

        public Task<SandboxInfo> Describe(SandboxHandle sandbox, CancellationToken cancellationToken) => throw Refused();

        public Task KeepAlive(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken) => throw Refused();

        public Task Pause(SandboxHandle sandbox, CancellationToken cancellationToken) => throw Refused();

        public Task<SandboxHandle> Resume(SandboxHandle sandbox, TimeSpan idle, CancellationToken cancellationToken) =>
            throw Refused();

        public Task Destroy(SandboxHandle sandbox, CancellationToken cancellationToken) => throw Refused();

        public IAsyncEnumerable<CommandOutput> Run(SandboxHandle sandbox, CommandRequest command, CancellationToken cancellationToken) =>
            throw Refused();

        public Task<Stream> ReadFile(SandboxHandle sandbox, string path, CancellationToken cancellationToken) => throw Refused();

        public Task WriteFile(SandboxHandle sandbox, string path, Stream content, CancellationToken cancellationToken) =>
            throw Refused();

        public Task<IReadOnlyList<SandboxEntry>> ListFiles(SandboxHandle sandbox, string path, CancellationToken cancellationToken) =>
            throw Refused();

        #endregion

        #region Private Methods

        private static SandboxProviderException Refused() =>
            new(SandboxFailure.NotSupported, "This test provider does nothing else.");

        #endregion
    }

    #endregion
}
