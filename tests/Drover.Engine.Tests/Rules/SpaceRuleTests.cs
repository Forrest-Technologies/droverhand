namespace Drover.Engine.Tests.Rules;

/// <summary>
/// Rules for every bot in a space, against a real database: one rule added once binds every bot, including one a
/// bot makes afterwards; it is checked before a bot's own; only a person can switch it off for one bot, and only
/// when it is not locked; no bot can change or remove it; and every change is in the audit log.
/// </summary>
public sealed class SpaceRuleTests(PostgresServer postgres)
{
    #region Every Bot

    [Fact]
    public async Task A_rule_for_all_bots_keeps_a_tool_from_running_in_a_bots_run()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read);
        var script = new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("I could not look it up.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        var rule = await AddForAll(world, NoLookups());
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Look it up");

        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        tools.Count("test.lookup").Should().Be(0);
        (await world.ReadEvents(runId))
            .Where(stored => stored.Type == RunEventTypes.RuleFired)
            .Select(RunWorld.Data<RuleFired>)
            .Should().ContainSingle().Which.RuleId.Should().Be(rule);
    }

    [Fact]
    public async Task A_bot_made_by_another_bot_after_the_rule_was_added_follows_it()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var rule = await AddForAll(world, NoLookups());

        var made = await world.Transact(services => services.GetRequiredService<BotService>().Create(
            new NewBot("Helper", string.Empty, "Answer briefly.", world.ConnectionId, null, world.BotId),
            AuditActor.BotFor(world.BotId, world.UserId),
            RunWorld.Token));
        made.Bot.Should().NotBeNull(made.Problem);
        var other = await world.Transact(services => services.GetRequiredService<BotService>().Create(
            new NewBot("Other", string.Empty, "Answer briefly.", world.ConnectionId, null, null),
            AuditActor.Person(world.UserId),
            RunWorld.Token));

        foreach (var botId in new[] { world.BotId, made.Bot!.Id, other.Bot!.Id })
        {
            var trial = await Try(world, botId);
            trial.Outcome.Should().NotBeNull($"bot {botId} follows the rule for all bots");
            trial.Outcome!.Rule.Id.Should().Be(rule);
            trial.Outcome.Effect.Should().Be(RuleEffect.Block);
        }
    }

    [Fact]
    public async Task Rules_for_all_bots_are_checked_before_a_bots_own()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var own = await world.Transact(async services => (await services.GetRequiredService<RuleService>()
            .Create(world.BotId, NoLookups("The bot's own"), world.UserId, RunWorld.Token)).Rule!.Rule.Id);
        var forAll = await AddForAll(world, NoLookups("For all bots"));

        var listed = await world.Transact(async services => await services.GetRequiredService<RuleService>().ListRules(world.BotId, RunWorld.Token));
        var trial = await Try(world, world.BotId);

        listed!.Select(found => found.Rule.Id).Should().Equal([forAll, own], "the space's rules come before the bot's own");
        trial.Outcome!.Rule.Id.Should().Be(forAll, "among rules with the same effect, the first in order decides");
        trial.Outcome.Applied.Select(rule => rule.Id).Should().Equal([forAll, own]);
    }

    #endregion

    #region Locking

    [Fact]
    public async Task A_rule_that_is_not_locked_can_be_switched_off_for_one_bot_by_a_person()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var other = await world.NewBotBeneath(null, "Other");
        var rule = await AddForAll(world, NoLookups());

        var off = await SetForBot(world, world.BotId, rule, on: false);

        off.Problem.Should().BeNull();
        off.Rule!.OffHere.Should().BeTrue();
        (await Try(world, world.BotId)).Outcome.Should().BeNull("the rule is off for this bot");
        (await Try(world, other)).Outcome!.Rule.Id.Should().Be(rule, "and still on for every other bot");

        (await SetForBot(world, world.BotId, rule, on: true)).Rule!.OffHere.Should().BeFalse();
        (await Try(world, world.BotId)).Outcome!.Rule.Id.Should().Be(rule);
    }

    [Fact]
    public async Task A_locked_rule_cannot_be_switched_off_for_a_bot_and_locking_switches_it_back_on()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var rule = await AddForAll(world, NoLookups());
        await SetForBot(world, world.BotId, rule, on: false);

        var locked = await world.Transact(services => services.GetRequiredService<RuleService>()
            .UpdateSpaceRule(rule, NoLookups() with { Locked = true }, world.UserId, RunWorld.Token));
        var refused = await SetForBot(world, world.BotId, rule, on: false);

        locked.Rule!.Rule.Locked.Should().BeTrue();
        locked.Rule.Rule.OffForBotIds.Should().BeEmpty("a locked rule is on for every bot");
        refused.Problem.Should().Be(RuleService.LockedForAllBots);
        (await Try(world, world.BotId)).Outcome!.Rule.Id.Should().Be(rule);
    }

    [Fact]
    public async Task No_bot_can_change_or_remove_a_rule_for_all_bots_and_a_bots_own_rule_route_cannot_reach_one()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var rule = await AddForAll(world, NoLookups());
        var weaker = NoLookups() with { Enabled = false };
        var asBot = AuditActor.BotFor(world.BotId, world.UserId);

        var changedByBot = await world.Transact(services => services.GetRequiredService<RuleService>().Update(world.BotId, rule, weaker, asBot, RunWorld.Token));
        var removedByBot = await world.Transact(services => services.GetRequiredService<RuleService>().Remove(world.BotId, rule, asBot, RunWorld.Token));
        var changedThroughBot = await world.Transact(services => services.GetRequiredService<RuleService>().Update(world.BotId, rule, weaker, world.UserId, RunWorld.Token));
        var removedThroughBot = await world.Transact(services => services.GetRequiredService<RuleService>().Remove(world.BotId, rule, world.UserId, RunWorld.Token));

        changedByBot.Should().Be(RuleChange.NotFound);
        removedByBot.Should().BeFalse();
        changedThroughBot.Should().Be(RuleChange.NotFound, "a bot's rules route only reaches the bot's own rules");
        removedThroughBot.Should().BeFalse();
        var stored = await world.Read(db => db.BotRules.AsNoTracking().SingleAsync(found => found.Id == rule, RunWorld.Token));
        stored.Enabled.Should().BeTrue();
    }

    [Fact]
    public async Task Locking_a_rule_writes_that_it_is_on_again_for_each_bot_it_was_off_for()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var other = await world.NewBotBeneath(null, "Other");
        var rule = await AddForAll(world, NoLookups());
        await SetForBot(world, world.BotId, rule, on: false);
        await SetForBot(world, other, rule, on: false);

        await world.Transact(services => services.GetRequiredService<RuleService>()
            .UpdateSpaceRule(rule, NoLookups() with { Locked = true }, world.UserId, RunWorld.Token));

        var backOn = await world.Read(db => db.AuditLog.AsNoTracking()
            .Where(entry => entry.Action == "space_rule.on_for_bot")
            .Select(entry => entry.TargetId)
            .ToListAsync(RunWorld.Token));
        backOn.Should().BeEquivalentTo([world.BotId, other]);
    }

    #endregion

    #region Checks And Audit

    [Fact]
    public async Task A_rule_for_all_bots_is_checked_as_a_bots_own_is()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());

        var unnamed = await world.Transact(services => services.GetRequiredService<RuleService>()
            .CreateSpaceRule(NoLookups(string.Empty), world.UserId, null, RunWorld.Token));
        var pattern = await world.Transact(services => services.GetRequiredService<RuleService>().CreateSpaceRule(
            new BotRuleBody("No codes", true, "before_reply", "block", [new("text_matches") { Pattern = "[0-9]{6}" }]),
            world.UserId,
            null,
            RunWorld.Token));

        unnamed.Rule.Should().BeNull();
        unnamed.Problem.Should().NotBeNullOrWhiteSpace();
        pattern.Rule.Should().BeNull("this server does not run patterns a person writes, at any level");
        pattern.Problem.Should().Be(RuleService.WrittenPatternsOff);
    }

    [Fact]
    public async Task A_space_may_not_hold_more_rules_for_all_bots_than_the_deployment_allows()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());

        for (var index = 0; index < DeploymentPolicy.SelfHostedMaxRulesPerBot; index++)
        {
            await AddForAll(world, NoLookups($"Sample rule {index}"));
        }

        var oneMore = await world.Transact(services => services.GetRequiredService<RuleService>()
            .CreateSpaceRule(NoLookups("One too many"), world.UserId, null, RunWorld.Token));

        oneMore.Rule.Should().BeNull();
        oneMore.Problem.Should().Be($"A space has at most {DeploymentPolicy.SelfHostedMaxRulesPerBot} rules for all bots. Remove one first.");
    }

    [Fact]
    public async Task Rules_for_all_bots_written_as_a_sentence_are_counted_as_what_stops_being_checked_without_a_decision_model()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var judged = new BotRuleBody("Ask before sending", true, "before_tool", "ask",
            [new("tool_kind") { ToolKinds = ["write", "critical"] }, new("judged") { Statement = "The tool sends a message." }]);
        await AddForAll(world, judged);
        await world.Transact(async services => (await services.GetRequiredService<RuleService>()
            .Create(world.BotId, judged with { Name = "The bot's own" }, world.UserId, RunWorld.Token)).Problem.Should().BeNull());
        await AddForAll(world, NoLookups());

        var view = await world.Transact(services => services.GetRequiredService<DecisionConnectionService>().Read(RunWorld.Token));

        view.JudgedRules.Should().Be(2, "the rule for all bots stops being checked too");
    }

    [Fact]
    public async Task Every_change_to_a_rule_for_all_bots_is_in_the_audit_log()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var rule = await AddForAll(world, NoLookups());
        await world.Transact(services => services.GetRequiredService<RuleService>()
            .UpdateSpaceRule(rule, NoLookups("Never look anything up"), world.UserId, RunWorld.Token));
        await SetForBot(world, world.BotId, rule, on: false);
        await SetForBot(world, world.BotId, rule, on: true);
        await world.Transact(services => services.GetRequiredService<RuleService>().RemoveSpaceRule(rule, world.UserId, RunWorld.Token));

        var entries = await world.Read(db => db.AuditLog.AsNoTracking()
            .Where(entry => entry.Action.StartsWith("space_rule."))
            .OrderBy(entry => entry.Id)
            .ToListAsync(RunWorld.Token));

        entries.Select(entry => (entry.Action, entry.TargetKind, entry.TargetId)).Should().Equal(
            ("space_rule.added", AuditTargets.Space, world.SpaceId),
            ("space_rule.changed", AuditTargets.Space, world.SpaceId),
            ("space_rule.off_for_bot", AuditTargets.Bot, world.BotId),
            ("space_rule.on_for_bot", AuditTargets.Bot, world.BotId),
            ("space_rule.removed", AuditTargets.Space, world.SpaceId));
        entries.Should().OnlyContain(entry => entry.ActorId == world.UserId && entry.Data.GetRawText().Contains(rule.ToString()));
    }

    #endregion

    #region Private Methods

    private static BotRuleBody NoLookups(string name = "No lookups") =>
        new(name, true, "before_tool", "block", [new("tool_is") { Tools = ["test.lookup"] }]);

    private static Task<Guid> AddForAll(RunWorld world, BotRuleBody body) =>
        world.Transact(async services =>
        {
            var change = await services.GetRequiredService<RuleService>().CreateSpaceRule(body, world.UserId, null, RunWorld.Token);
            change.Problem.Should().BeNull();
            return change.Rule!.Rule.Id;
        });

    private static Task<RuleChange> SetForBot(RunWorld world, Guid botId, Guid ruleId, bool on) =>
        world.Transact(services => services.GetRequiredService<RuleService>().SetSpaceRuleForBot(botId, ruleId, on, world.UserId, RunWorld.Token));

    // "Try it" loads the rules a run loads and decides with the evaluator a run uses.
    private static Task<RuleTrial> Try(RunWorld world, Guid botId) =>
        world.WithService<RuleService, RuleTrial>(service => service.Try(
            botId,
            new TryRulesRequest("before_tool", "test.lookup", "{}", null),
            RunWorld.Token));

    #endregion
}
