namespace Drover.Engine.Tests;

/// <summary>
/// The effective rule for a space is the deployment's rule narrowed by the space's settings in
/// <c>spaces.settings</c>, read from a real database. A space can narrow and cannot loosen.
/// </summary>
public sealed class PolicyServiceTests(PostgresServer postgres) : IAsyncLifetime
{
    #region Private Fields

    private TestDatabase database = null!; // set first thing in InitializeAsync

    #endregion

    #region Interface Implementations

    public async ValueTask InitializeAsync() => database = await postgres.CreateDatabase();

    public async ValueTask DisposeAsync()
    {
        await database.DisposeAsync();
        GC.SuppressFinalize(this);
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_space_with_no_settings_gets_the_deployment_rules()
    {
        var space = await SeedSpace(new SpaceSettings());

        var selfHosted = await Effective(DeploymentPolicy.SelfHosted, space);
        var hosted = await Effective(DeploymentPolicy.Hosted, space);

        selfHosted.Should().Be(new EffectivePolicy(AllowPrivateAddresses: true, AutoLoadRemoteImages: false));
        hosted.Should().Be(new EffectivePolicy(AllowPrivateAddresses: false, AutoLoadRemoteImages: false));
    }

    [Fact]
    public async Task A_space_can_forbid_private_addresses_that_the_deployment_allows()
    {
        var space = await SeedSpace(new SpaceSettings { AllowPrivateAddresses = false });

        var effective = await Effective(DeploymentPolicy.SelfHosted, space);

        effective.AllowPrivateAddresses.Should().BeFalse();
    }

    [Fact]
    public async Task A_space_cannot_allow_private_addresses_that_the_deployment_forbids()
    {
        var space = await SeedSpace(new SpaceSettings { AllowPrivateAddresses = true });

        var effective = await Effective(DeploymentPolicy.Hosted, space);

        effective.AllowPrivateAddresses.Should().BeFalse();
    }

    [Fact]
    public async Task A_space_can_turn_on_remote_images_only_where_the_deployment_lets_it()
    {
        var space = await SeedSpace(new SpaceSettings { AutoLoadRemoteImages = true });

        var selfHosted = await Effective(DeploymentPolicy.SelfHosted, space);
        var hosted = await Effective(DeploymentPolicy.Hosted, space);

        selfHosted.AutoLoadRemoteImages.Should().BeTrue();
        hosted.AutoLoadRemoteImages.Should().BeFalse();
    }

    [Fact]
    public async Task A_deployment_rule_tightened_by_the_operator_cannot_be_loosened_by_a_space()
    {
        var tightened = DeploymentPolicy.SelfHosted with { SpaceMayAutoLoadRemoteImages = false };
        var space = await SeedSpace(new SpaceSettings { AutoLoadRemoteImages = true });

        var effective = await Effective(tightened, space);

        effective.AutoLoadRemoteImages.Should().BeFalse();
    }

    [Fact]
    public async Task A_space_can_lower_the_cap_on_its_bots_and_cannot_raise_it_past_the_deployment()
    {
        await using var provider = Build(DeploymentPolicy.Hosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();

        policies.MaxBots(new SpaceSettings()).Should().Be(DeploymentPolicy.HostedMaxBotsPerSpace);
        policies.MaxBots(new SpaceSettings { MaxBots = 3 }).Should().Be(3);
        policies.MaxBots(new SpaceSettings { MaxBots = 100_000 }).Should().Be(DeploymentPolicy.HostedMaxBotsPerSpace);
    }

    [Fact]
    public async Task A_space_can_lower_generated_look_options_and_cannot_raise_past_the_deployment()
    {
        await using var provider = Build(DeploymentPolicy.Hosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();

        policies.MaxGeneratedLookOptions(new SpaceSettings()).Should().Be(4);
        policies.MaxGeneratedLookOptions(new SpaceSettings { MaxGeneratedLookOptions = 2 }).Should().Be(2);
        policies.MaxGeneratedLookOptions(new SpaceSettings { MaxGeneratedLookOptions = 20 }).Should().Be(4);
    }

    [Fact]
    public async Task A_space_can_lower_the_animated_look_limits_and_cannot_raise_them_past_the_deployment()
    {
        await using var provider = Build(DeploymentPolicy.Hosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();

        policies.MaxLookFramesPerState(new SpaceSettings()).Should().Be(DeploymentPolicy.HostedMaxLookFramesPerState);
        policies.MaxLookFramesPerState(new SpaceSettings { MaxLookFramesPerState = 4 }).Should().Be(4);
        policies.MaxLookFramesPerState(new SpaceSettings { MaxLookFramesPerState = 40 }).Should().Be(DeploymentPolicy.HostedMaxLookFramesPerState);

        policies.MaxLookFrameEdgePixels(new SpaceSettings()).Should().Be(DeploymentPolicy.HostedMaxLookFrameEdgePixels);
        policies.MaxLookFrameEdgePixels(new SpaceSettings { MaxLookFrameEdgePixels = 128 }).Should().Be(128);
        policies.MaxLookFrameEdgePixels(new SpaceSettings { MaxLookFrameEdgePixels = 1024 }).Should().Be(DeploymentPolicy.HostedMaxLookFrameEdgePixels);
    }

    [Fact]
    public async Task A_space_can_lower_each_delegation_budget_and_cannot_raise_one_past_the_deployment()
    {
        await using var provider = Build(DeploymentPolicy.Hosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var ceilings = new DelegationLimits(DeploymentPolicy.DelegationDepth, DeploymentPolicy.HostedMaxRunsPerDelegationTree, DeploymentPolicy.HostedMaxDelegationTreeCostCents);

        policies.Delegation(new SpaceSettings()).Should().Be(ceilings);
        policies.Delegation(new SpaceSettings { MaxDelegationDepth = 2, MaxRunsPerDelegationTree = 7, MaxDelegationTreeCostCents = 99 })
            .Should().Be(new DelegationLimits(2, 7, 99));
        policies.Delegation(new SpaceSettings { MaxDelegationDepth = 50, MaxRunsPerDelegationTree = 5000, MaxDelegationTreeCostCents = 1_000_000 })
            .Should().Be(ceilings);
        policies.Delegation(new SpaceSettings { MaxDelegationTreeCostCents = 250 }).MaxCost.Should().Be(2.50m);
    }

    [Fact]
    public async Task A_space_and_then_a_bot_can_lower_each_limit_on_one_run_and_neither_can_raise_one()
    {
        await using var provider = Build(DeploymentPolicy.Hosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var ceilings = new RunCeilings(
            DeploymentPolicy.HostedMaxStepsPerRun,
            DeploymentPolicy.HostedMaxTokensPerRun,
            DeploymentPolicy.HostedMaxRunsPerDelegationTree - 1,
            DeploymentPolicy.HostedMaxUnmeteredModelCallsPerRun)
        {
            MaxJudgedChecks = DeploymentPolicy.HostedMaxJudgedChecksPerRun,
        };

        policies.Runs(new SpaceSettings()).Should().Be(ceilings);
        policies.Runs(new SpaceSettings { MaxStepsPerRun = 5000, MaxTokensPerRun = int.MaxValue, MaxJudgedChecksPerRun = 5000 }).Should().Be(ceilings);
        policies.Runs(new SpaceSettings { MaxStepsPerRun = 8, MaxTokensPerRun = 90_000, MaxRunsPerDelegationTree = 3, MaxJudgedChecksPerRun = 7 })
            .Should().Be(new RunCeilings(8, 90_000, 2, DeploymentPolicy.HostedMaxUnmeteredModelCallsPerRun) { MaxJudgedChecks = 7 });
        ceilings.NarrowedBy(new RunLimits()).Should().Be(ceilings);
        ceilings.NarrowedBy(new RunLimits { MaxSteps = 4, MaxDelegations = 0 }).Should().Be(ceilings with { MaxSteps = 4, MaxDelegations = 0 });
        ceilings.NarrowedBy(new RunLimits { MaxSteps = int.MaxValue, MaxTokens = int.MaxValue, MaxDelegations = 50, MaxJudgedChecks = 201 }).Should().Be(ceilings);
        ceilings.NarrowedBy(new RunLimits { MaxJudgedChecks = 3 }).Should().Be(ceilings with { MaxJudgedChecks = 3 });
    }

    [Fact]
    public async Task A_space_and_bot_limit_are_narrowed_by_an_operator_set_ceiling()
    {
        await using var provider = Build(DeploymentPolicy.SelfHosted with { MaxStepsPerRun = 100 });
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();

        policies.Runs(new SpaceSettings()).MaxSteps.Should().Be(100, "the operator's ceiling is the space's own default");
        policies.Runs(new SpaceSettings { MaxStepsPerRun = 5000 }).MaxSteps.Should().Be(100, "a space cannot raise the operator's ceiling");
        policies.Runs(new SpaceSettings { MaxStepsPerRun = 8 }).MaxSteps.Should().Be(8, "a lower space value is kept");

        var ceilings = policies.Runs(new SpaceSettings());
        ceilings.NarrowedBy(new RunLimits()).MaxSteps.Should().Be(100, "a bot with no limit of its own gets the ceiling");
        ceilings.NarrowedBy(new RunLimits { MaxSteps = 5000 }).MaxSteps.Should().Be(100, "a bot cannot raise the ceiling");
        ceilings.NarrowedBy(new RunLimits { MaxSteps = 4 }).MaxSteps.Should().Be(4, "a lower bot value is kept");
    }

    [Fact]
    public async Task A_space_can_only_lower_the_unmetered_model_call_bound()
    {
        await using var provider = Build(DeploymentPolicy.SelfHosted);
        await using var scope = provider.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();

        policies.Runs(new SpaceSettings()).MaxUnmeteredModelCalls.Should().Be(200);
        policies.Runs(new SpaceSettings { MaxUnmeteredModelCallsPerRun = 5000 }).MaxUnmeteredModelCalls
            .Should().Be(200, "a space cannot raise the deployment's bound");
        var lowered = policies.Runs(new SpaceSettings { MaxUnmeteredModelCallsPerRun = 20 });
        lowered.MaxUnmeteredModelCalls.Should().Be(20);
        lowered.NarrowedBy(new RunLimits()).MaxUnmeteredModelCalls.Should().Be(20, "a bot has no setting for this bound");
    }

    [Fact]
    public async Task Sandbox_retention_keeps_the_default_unless_the_deployment_caps_it_lower()
    {
        await using (var provider = Build(DeploymentPolicy.SelfHosted))
        {
            var policies = provider.GetRequiredService<PolicyService>();
            policies.SandboxRetention().Should().Be(TimeSpan.FromDays(PolicyService.DefaultSandboxRetentionDays));
        }

        await using (var tightened = Build(DeploymentPolicy.SelfHosted with { MaxSandboxRetentionDays = 3 }))
        {
            var policies = tightened.GetRequiredService<PolicyService>();
            policies.SandboxRetention().Should().Be(TimeSpan.FromDays(3));
        }

        await using (var hosted = Build(DeploymentPolicy.Hosted))
        {
            var policies = hosted.GetRequiredService<PolicyService>();
            policies.SandboxRetention().Should().Be(TimeSpan.FromDays(PolicyService.DefaultSandboxRetentionDays), "the hosted cap of fourteen days is above the default");
        }

        await using (var capped = Build(DeploymentPolicy.Hosted with { MaxSandboxRetentionDays = 2 }))
        {
            var policies = capped.GetRequiredService<PolicyService>();
            policies.SandboxRetention().Should().Be(TimeSpan.FromDays(2));
        }
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private ServiceProvider Build(DeploymentPolicy policy)
    {
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddDroverData(database.AppConnectionString);
        services.AddDroverEngine();
        services.AddSingleton<IOptions<DeploymentPolicyOptions>>(
            Options.Create(new DeploymentPolicyOptions { Rules = policy }));
        services.AddScoped<PolicyService>();
        return services.BuildServiceProvider();
    }

    private async Task<(Guid SpaceId, Guid UserId)> SeedSpace(SpaceSettings settings)
    {
        var userId = Guid.CreateVersion7();
        var spaceId = Guid.CreateVersion7();
        await using var provider = Build(DeploymentPolicy.SelfHosted);
        await using var scope = provider.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var email = $"{userId:N}@example.test";
        var created = await scope.ServiceProvider.GetRequiredService<UserManager<User>>().CreateAsync(
            new User { Id = userId, UserName = email, Email = email, DisplayName = "Owner" },
            $"pw-{Convert.ToHexString(RandomNumberGenerator.GetBytes(12))}");
        created.Succeeded.Should().BeTrue();
        db.Spaces.Add(new Space
        {
            Id = spaceId,
            Kind = SpaceKind.Personal,
            Name = "Owner",
            Slug = $"personal-{spaceId:N}",
            Settings = settings,
        });
        db.Memberships.Add(new Membership { SpaceId = spaceId, UserId = userId, Role = MembershipRole.Owner });
        await work.Commit(Token);
        return (spaceId, userId);
    }

    private async Task<EffectivePolicy> Effective(DeploymentPolicy policy, (Guid SpaceId, Guid UserId) space)
    {
        await using var provider = Build(policy);
        await using var scope = provider.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(space.SpaceId, space.UserId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var effective = await scope.ServiceProvider.GetRequiredService<PolicyService>().GetEffective(space.SpaceId, Token);
        await work.Commit(Token);
        return effective;
    }

    #endregion
}
