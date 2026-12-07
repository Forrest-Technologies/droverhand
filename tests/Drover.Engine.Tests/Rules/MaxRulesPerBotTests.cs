namespace Drover.Engine.Tests.Rules;

/// <summary>
/// The deployment's cap on how many rules one bot may hold: the default refuses past it, and a self-hosted operator
/// who raises it lets more rules in. The hosted preset keeps the default.
/// </summary>
public sealed class MaxRulesPerBotTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_bot_may_not_hold_more_rules_than_the_deployment_allows()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.IdleHost();

        var refused = await CreateRules(world, host, DeploymentPolicy.SelfHostedMaxRulesPerBot);

        refused.Should().BeNull();
        var oneMore = await Create(world, host, "One too many");
        oneMore.Problem.Should().Be($"A bot has at most {DeploymentPolicy.SelfHostedMaxRulesPerBot} rules of its own. Remove one first.");
    }

    [Fact]
    public async Task A_self_hosted_operator_who_raises_the_cap_lets_a_bot_hold_more_rules()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var raised = DeploymentPolicy.SelfHosted with { MaxRulesPerBot = DeploymentPolicy.SelfHostedMaxRulesPerBot + 2 };
        var host = world.IdleHost(services =>
            services.AddSingleton<IOptions<DeploymentPolicyOptions>>(Options.Create(new DeploymentPolicyOptions { Rules = raised })));

        var refused = await CreateRules(world, host, DeploymentPolicy.SelfHostedMaxRulesPerBot + 1);

        refused.Should().BeNull();
    }

    #endregion

    #region Private Methods

    private static async Task<string?> CreateRules(RunWorld world, EngineHost host, int count)
    {
        for (var index = 0; index < count; index++)
        {
            var change = await Create(world, host, $"Rule {index}");
            if (change.Problem is not null || change.Rule is null)
            {
                return change.Problem ?? "no rule";
            }
        }

        return null;
    }

    private static Task<RuleChange> Create(RunWorld world, EngineHost host, string name) =>
        AsPerson(world, host, world.UserId, services => services.GetRequiredService<RuleService>()
            .Create(world.BotId, new BotRuleBody(name, true, "before_reply", "block",
                [new("text_contains") { Entries = [name] }]), world.UserId, RunWorld.Token));

    private static async Task<T> AsPerson<T>(RunWorld world, EngineHost host, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = host.Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(world.SpaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(RunWorld.Token);
        var result = await work(scope.ServiceProvider);
        await transaction.Commit(RunWorld.Token);
        return result;
    }

    #endregion
}
