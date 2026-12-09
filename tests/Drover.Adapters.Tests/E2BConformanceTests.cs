namespace Drover.Adapters.Tests;

/// <summary>The E2B adapter through the shared sandbox suite, against recorded answers in Fixtures/e2b.</summary>
public sealed class E2BConformanceTests : SandboxProviderConformance
{
    #region Private Fields

    /// <summary>
    /// Scenarios that exist to prove real behavior, so their fixtures may only be captured from the live service, never
    /// written by hand. Until a live run has captured them they run only in <see cref="E2BLiveConformanceTests"/>.
    /// Remove a name here in the change that adds its captured fixture.
    /// </summary>
    private static readonly string[] awaitingCapture =
    [
        SandboxScenarios.PausesAtTheIdleTime,
        SandboxScenarios.AllowsOnlyListedHosts,
        SandboxScenarios.OpenDeniesPrivateRanges,
        SandboxScenarios.CreatesWithTheAskedCpu,
        SandboxScenarios.ClosesIpv6WithIpv4,
    ];

    #endregion

    #region Properties

    /// <summary>The scenarios for what the rig's provider claims, less those still waiting for a live capture.</summary>
    public static TheoryData<string> Claimed { get; } =
        [.. ScenarioNamesFor(E2BRig.Claims()).Except(awaitingCapture)];

    #endregion

    #region Public Methods

    [Theory]
    [MemberData(nameof(Claimed))]
    public Task Passes_the_sandbox_suite(string scenario) => RunScenario(scenario);

    #endregion

    #region Adapter Hooks

    protected override SandboxUnderTest Start(string scenario) => E2BRig.Start(scenario, E2BRig.ForScenario(scenario)).Subject;

    #endregion
}
