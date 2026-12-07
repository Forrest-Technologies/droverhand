namespace Drover.Server.Tests;

/// <summary>Runtime discovery is signed-in, deployment-filtered, and never instantiates a runtime.</summary>
public sealed class AgentRuntimeEndpointTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Constants

    private const string Route = "/api/agent-runtimes";

    private const string SampleKind = "sample_runtime";

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_list_holds_every_registered_runtime_the_policy_allows()
    {
        var (client, _, _) = await SetUpFirstAccount();
        using var response = await client.Get(Route);

        response.StatusCode.Should().Be(HttpStatusCode.OK);
        var runtimes = await response.Content.ReadFromJsonAsync<List<AgentRuntimeResponse>>(Token);
        runtimes!.Select(runtime => runtime.Kind).Should().Equal(AgentRuntimeDescriptor.DefaultKind, SampleKind);
        runtimes![1].NeedsSandbox.Should().BeTrue();
    }

    [Fact]
    public async Task Runtime_discovery_requires_sign_in()
    {
        using var response = await NewClient().Get(Route);

        response.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public void The_hosted_list_keeps_the_default_and_only_adds_named_kinds()
    {
        var defaults = new DeploymentPolicyOptions { Rules = DeploymentPolicy.Hosted };
        var optedIn = new DeploymentPolicyOptions { Rules = DeploymentPolicy.Hosted with { AllowedAgentRuntimeKinds = [SampleKind] } };
        var builtIn = Registration(AgentRuntimeDescriptor.DefaultKind);
        var sample = Registration(SampleKind);
        var other = Registration("another_runtime");

        new AgentRuntimeCatalog([sample, builtIn, other], Options.Create(defaults)).Offered()
            .Select(runtime => runtime.Kind).Should().Equal(AgentRuntimeDescriptor.DefaultKind);
        var catalog = new AgentRuntimeCatalog([sample, builtIn, other], Options.Create(optedIn));
        catalog.Offered().Select(runtime => runtime.Kind).Should().Equal(AgentRuntimeDescriptor.DefaultKind, SampleKind);
        catalog.Find("another_runtime").Should().BeNull();
    }

    [Fact]
    public void Duplicate_runtime_kinds_are_refused()
    {
        var registration = Registration(AgentRuntimeDescriptor.DefaultKind);
        var options = Options.Create(new DeploymentPolicyOptions());

        FluentActions.Invoking(() => new AgentRuntimeCatalog([registration, registration], options))
            .Should().Throw<InvalidOperationException>().WithMessage("*built_in*registered more than once*");
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddAgentRuntime(Descriptor(SampleKind), DoNotCreate);

    #endregion

    #region Private Methods

    private static AgentRuntimeRegistration Registration(string kind) =>
        new(Descriptor(kind), DoNotCreate);

    private static AgentRuntimeDescriptor Descriptor(string kind) => new(kind, kind, [], [], true);

    private static IAgentRuntime DoNotCreate(IServiceProvider serviceProvider) =>
        throw new InvalidOperationException("Discovery does not create a runtime.");

    #endregion
}
