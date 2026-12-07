namespace Drover.Engine.Tests.Runs;

/// <summary>
/// The space's approval level inside a real run: which tools set to Ask run without a person, and what the level never
/// loosens (rules, tools that always ask, the deployment's floor, a bot's own level).
/// </summary>
public sealed class ApprovalLevelTests(PostgresServer postgres)
{
    #region Never Ask

    [Fact]
    public async Task By_default_a_tool_set_to_ask_does_not_run_without_a_person()
    {
        await using var world = await Writing();
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task A_space_set_to_never_ask_runs_a_tool_set_to_ask()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        world.StartHost();

        await ExpectRan(world);
    }

    [Fact]
    public async Task A_block_rule_still_blocks_when_the_space_never_asks()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        await AddRule(world, "No writes", RuleEffect.Block);
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task An_ask_rule_still_refuses_when_the_space_never_asks()
    {
        await using var world = await Writing(GrantEffect.Allow);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        await AddRule(world, "Ask before writes", RuleEffect.Ask);
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task A_tool_that_always_asks_a_person_still_asks_when_the_space_never_asks()
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write).RequirePerson("test.write");
        await using var world = await Writing(tools: tools);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Write it");
        await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        tools.Count("test.write").Should().Be(0);
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.PendingApproval);
    }

    [Fact]
    public async Task A_deployment_that_keeps_ask_asking_refuses_even_when_the_space_says_never_ask()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        world.StartHost(replaceServices: services =>
            services.AddSingleton<IOptions<DeploymentPolicyOptions>>(Options.Create(new DeploymentPolicyOptions { Rules = DeploymentPolicy.SelfHosted with { LoosestApprovalLevel = ApprovalLevel.AskBeforeWrites } })));

        await ExpectRefused(world);
    }

    #endregion

    #region A Bot's Own Level

    [Fact]
    public async Task A_bot_that_chose_its_own_level_keeps_it_when_the_space_never_asks()
    {
        await using var world = await Writing();
        await SetBotLevel(world, ApprovalLevel.AskBeforeWrites);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task A_bot_that_chose_never_ask_runs_the_tool_while_the_space_asks()
    {
        await using var world = await Writing();
        await SetBotLevel(world, ApprovalLevel.NeverAsk);
        world.StartHost();

        await ExpectRan(world);
    }

    [Fact]
    public async Task A_locked_space_keeps_a_looser_bot_at_the_space_level()
    {
        await using var world = await Writing();
        await SetBotLevel(world, ApprovalLevel.NeverAsk);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.AskBeforeWrites, ApprovalLevelLocked = true });
        world.StartHost();

        await ExpectRefused(world);
    }

    #endregion

    #region Ask Before Risky Actions

    [Fact]
    public async Task Asking_before_risky_actions_runs_a_contained_write()
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write).Mark("test.write", ToolRisk.Contained);
        await using var world = await Writing(tools: tools);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.AskBeforeRisky });
        world.StartHost();

        await ExpectRan(world);
    }

    [Fact]
    public async Task Asking_before_risky_actions_still_refuses_a_risky_tool()
    {
        var tools = new TestTools().Add("test.write", ToolSensitivity.Write).Mark("test.write", ToolRisk.Risky);
        await using var world = await Writing(tools: tools);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.AskBeforeRisky });
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task Asking_before_risky_actions_refuses_a_tool_with_no_risk_mark()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.AskBeforeRisky });
        world.StartHost();

        await ExpectRefused(world);
    }

    #endregion

    #region The Bot Tree

    [Fact]
    public async Task A_child_bot_set_to_never_ask_is_held_to_its_parents_stricter_level()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        await SetBotLevel(world, ApprovalLevel.NeverAsk);
        await PutUnderParent(world, ApprovalLevel.AskBeforeWrites);
        world.StartHost();

        await ExpectRefused(world);
    }

    [Fact]
    public async Task A_child_bot_under_a_parent_that_never_asks_runs_the_tool()
    {
        await using var world = await Writing();
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        await PutUnderParent(world, null);
        world.StartHost();

        await ExpectRan(world);
    }

    #endregion

    #region Each Call Reads Its Own Level

    [Fact]
    public async Task A_level_tightened_during_a_run_holds_the_next_call_in_that_run()
    {
        RunWorld? running = null;
        var tools = new TestTools()
            .Add("test.tighten", ToolSensitivity.Write, async (_, _) =>
            {
                await running!.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.AskBeforeWrites });
                return JsonElement.Parse("""{"ok":true}""");
            })
            .Mark("test.tighten", ToolRisk.Contained)
            .Add("test.write", ToolSensitivity.Write)
            .Mark("test.write", ToolRisk.Contained);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_tighten")], [new ToolCallOutput("c2", "test_write")], [new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        running = world;
        await world.Grant("test.tighten", GrantEffect.Ask);
        await world.Grant("test.write", GrantEffect.Ask);
        await world.SetSpaceSettings(new SpaceSettings { ApprovalLevel = ApprovalLevel.NeverAsk });
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Tighten, then write");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        tools.Count("test.tighten").Should().Be(1);
        tools.Count("test.write").Should().Be(0, "the level is read again for every call, never kept from an earlier one");
    }

    #endregion

    #region Private Methods

    private async Task<RunWorld> Writing(GrantEffect effect = GrantEffect.Ask, TestTools? tools = null)
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_write")], [new TextOutput("Done.")]);
        var world = await RunWorld.Create(postgres, script, tools ?? new TestTools().Add("test.write", ToolSensitivity.Write));
        await world.Grant("test.write", effect);
        return world;
    }

    private static async Task ExpectRan(RunWorld world)
    {
        var runId = await world.Post(await world.NewThread(), "Write it");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Tools.Count("test.write").Should().Be(1);
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.Status == ToolCallStatus.Completed);
    }

    private static async Task ExpectRefused(RunWorld world)
    {
        var runId = await world.Post(await world.NewThread(), "Write it");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Tools.Count("test.write").Should().Be(0);
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    private static Task<bool> SetBotLevel(RunWorld world, ApprovalLevel level) =>
        world.Read(async db =>
        {
            (await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token)).ApprovalLevel = level;
            return true;
        });

    /// <summary>
    /// Makes the run's bot the child of a new bot at <paramref name="parentLevel"/> (null follows the space), holding
    /// the test tool at Ask so the child's own grant is within its ceiling.
    /// </summary>
    private static async Task PutUnderParent(RunWorld world, ApprovalLevel? parentLevel)
    {
        var parentId = await world.Read(async db =>
        {
            var child = await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token);
            var parent = new Bot
            {
                Name = "Parent",
                Handle = "parent",
                Instructions = "Answer briefly.",
                ModelConnectionId = child.ModelConnectionId,
                Model = child.Model,
                ApprovalLevel = parentLevel,
            };
            db.Bots.Add(parent);
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = parent.Id, DescendantBotId = parent.Id, Distance = 0 });
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = parent.Id, DescendantBotId = child.Id, Distance = 1 });
            child.ParentBotId = parent.Id;
            child.Depth = 1;
            return parent.Id;
        });
        await world.GrantTo(parentId, "test.write", GrantEffect.Ask);
    }

    private static Task<Guid> AddRule(RunWorld world, string name, RuleEffect effect) =>
        world.Read(db =>
        {
            var conditions = new[] { new RuleCondition { Kind = RuleConditionKind.ToolIs, Tools = ["test.write"] } };
            RuleValidator.FindProblem(name, RuleCheckpoint.BeforeTool, effect, conditions).Should().BeNull();
            var rule = new BotRule { BotId = world.BotId, Name = name, Enabled = true, Checkpoint = RuleCheckpoint.BeforeTool, Effect = effect, Conditions = [.. conditions] };
            db.BotRules.Add(rule);
            return Task.FromResult(rule.Id);
        });

    #endregion
}
