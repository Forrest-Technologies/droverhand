namespace Drover.Adapters.Tests;

/// <summary>
/// The Docker adapter through the shared sandbox suite, against recorded answers in Fixtures/docker. The HTTP answers
/// are the engine's, and each started exec replays the bytes the engine sent on its raw stream. The files were
/// captured by running <see cref="DockerLiveConformanceTests"/> with DROVER_TEST_DOCKER_CAPTURE set.
/// </summary>
public sealed class DockerConformanceTests : SandboxProviderConformance
{
    #region Properties

    /// <summary>The scenarios for what the rig's provider claims.</summary>
    public static TheoryData<string> Claimed { get; } = ScenariosFor(DockerRig.Claims());

    #endregion

    #region Public Methods

    [Theory]
    [MemberData(nameof(Claimed))]
    public Task Passes_the_sandbox_suite(string scenario) => RunScenario(scenario);

    #endregion

    #region Adapter Hooks

    protected override SandboxUnderTest Start(string scenario) => DockerRig.Start(scenario, DockerRig.ForScenario(scenario)).Subject;

    #endregion
}
