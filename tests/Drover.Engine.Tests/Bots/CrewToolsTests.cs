namespace Drover.Engine.Tests.Bots;

/// <summary>
/// The crew tools over real PostgreSQL: a bot makes, lists, changes, pauses, and removes the bots beneath it, through
/// a real run with the scripted model and by calling the tools directly, and is refused everything else in words.
/// </summary>
public sealed class CrewToolsTests(PostgresServer postgres)
{
    #region Private Fields

    private Guid otherSpace;

    private Guid otherPerson;

    private Guid otherConnection;

    #endregion

    #region Through A Run

    [Fact]
    public async Task A_bot_makes_a_bot_beneath_itself_in_a_run_and_the_new_bot_records_its_maker_and_holds_no_more_than_it()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search carefully."}""")],
            [new TextOutput("Scout is ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await SetGrant(world, world.BotId, "crew.add", GrantEffect.Allow);
        await SetGrant(world, world.BotId, "time.now", GrantEffect.Ask);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "We need someone to find sources.");
        var waiting = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        waiting.Status.Should().Be(RunStatus.Waiting, "making a bot always waits for a person, even where crew.add is set to allow");
        (await CountBots(world)).Should().Be(1, "nothing is made before a person says yes");
        (await world.Decide((await world.ReadToolCalls(runId)).Single().Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var lead = await ReadBot(world, world.BotId);
        var scout = await world.Read(db => db.Bots.AsNoTracking().SingleAsync(bot => bot.Name == "Scout", RunWorld.Token));
        scout.Should().Match<Bot>(bot => bot.ParentBotId == world.BotId && bot.Depth == 1
            && bot.CreatedByBotId == world.BotId && bot.CreatedByUserId == world.UserId
            && bot.DescriptionForBots == "Finds sources." && bot.Instructions == "Search carefully."
            && bot.ModelConnectionId == lead.ModelConnectionId && bot.Model == lead.Model
            && bot.SandboxPolicy == SandboxPolicy.None && bot.Status == BotStatus.Active);

        var grants = await OwnGrants(world, scout.Id);
        grants.Keys.Should().BeEquivalentTo([.. BuiltinTools.GrantedToNewBots, .. AutomationTools.AskedByDefault], "a bot made beneath a parent never gets the crew tools by default");
        grants["time.now"].Should().Match<ToolGrant>(grant => grant.Effect == GrantEffect.Ask
            && grant.GrantedByBotId == world.BotId && grant.GrantedByUserId == world.UserId);

        var created = (await AuditAbout(world, scout.Id)).Single(entry => entry.Action == "bot.created");
        created.Should().Match<AuditLogEntry>(entry => entry.ActorKind == ActorKind.Bot && entry.ActorId == world.BotId);
        created.Data.GetProperty("for_user_id").GetGuid().Should().Be(world.UserId);
        created.Data.GetProperty("parent_bot_id").GetGuid().Should().Be(world.BotId);

        var completed = (await world.ReadEvents(runId)).Where(stored => stored.Type == RunEventTypes.ToolCompleted).Select(RunWorld.Data<ToolCompleted>);
        completed.Should().ContainSingle().Which.Outcome.Should().Be("completed");
        script.Requests[1].Should().Contain(message => message.Role == "tool" && message.Summary.Contains(scout.Id.ToString(), StringComparison.Ordinal));
    }

    [Fact]
    public async Task With_the_default_grant_of_ask_the_run_waits_and_no_bot_exists_until_a_person_approves()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""")],
            [new TextOutput("Scout is ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Make a scout.");
        var waiting = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
        waiting.StatusReason.Should().Be(RunReasons.AwaitingApproval);
        (await CountBots(world)).Should().Be(1, "nothing is made before a person says yes");
        var requested = (await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.ToolRequested);
        RunWorld.Data<ToolRequested>(requested).Effect.Should().Be("ask");
        var asked = RunWorld.Data<ToolApprovalRequested>((await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.ToolApprovalRequested));
        asked.Details.Should().Equal(
            new ToolApprovalDetail(ToolApprovalRequested.ModelDetail, "scripted"),
            new ToolApprovalDetail(ToolApprovalRequested.BeneathDetail, "Helper"));

        (await world.Decide((await world.ReadToolCalls(runId)).Single().Id, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
        var done = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        done.Status.Should().Be(RunStatus.Completed, done.Error?.Message);
        (await CountBots(world)).Should().Be(2);
    }

    [Fact]
    public async Task Where_the_server_does_not_let_bots_build_bots_no_crew_tool_is_granted_offered_or_run()
    {
        var policy = DeploymentPolicy.SelfHosted with { AllowBotsBuildingBots = false };
        var script = new ScriptedModel([new TextOutput("I cannot.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: services => UsePolicy(services, policy));

        (await OwnGrants(world, world.BotId)).Keys.Should().BeEquivalentTo([.. BuiltinTools.GrantedToNewBots, .. AutomationTools.AskedByDefault], "a new bot at the top is granted no crew tool");
        await SetGrant(world, world.BotId, "crew.add", GrantEffect.Allow);
        var host = world.StartHost();
        var runId = await world.Post(await world.NewThread(), "Make a scout.");
        await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
        var call = async () => await Tool(host, "crew.add").Run(Call(world, host, world.BotId, """{"name":"Scout"}"""), RunWorld.Token);

        world.Model.ToolsOffered[0].Should().NotContain("crew_add", "a granted crew tool is not offered where the rule is off");
        (await call.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(nameof(DeploymentPolicy.AllowBotsBuildingBots));
        (await CountBots(world)).Should().Be(1);
    }

    #endregion

    #region Calling The Tools

    [Fact]
    public async Task A_bot_lists_changes_pauses_resumes_and_removes_the_bots_beneath_it_and_each_change_names_it()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""");
        var trackerId = await Add(world, host, world.BotId, $$"""{"name":"Tracker","description":"Follows leads.","instructions":"Track.","parent_id":"{{scoutId}}"}""");

        var listed = await Run(world, host, world.BotId, "crew.list", "{}");
        var changed = await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{trackerId}}","name":"Finder","description":"Finds people.","instructions":"Find."}""");
        await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{trackerId}}","status":"paused"}""");
        var paused = await ReadBot(world, trackerId);
        await Run(world, host, scoutId, "crew.change", $$"""{"bot_id":"{{trackerId}}","status":"active"}""");
        var resumed = await ReadBot(world, trackerId);
        var removed = await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}","beneath":"remove"}""");

        listed.GetProperty("bots").EnumerateArray().Select(bot => (bot.GetProperty("id").GetGuid(), bot.GetProperty("parent_id").GetGuid(), bot.GetProperty("description").GetString()))
            .Should().Equal((scoutId, world.BotId, "Finds sources."), (trackerId, scoutId, "Follows leads."));
        changed.GetProperty("name").GetString().Should().Be("Finder");
        (await ReadBot(world, trackerId)).Should().Match<Bot>(bot => bot.Name == "Finder" && bot.DescriptionForBots == "Finds people." && bot.Instructions == "Find.");
        paused.Status.Should().Be(BotStatus.Paused);
        resumed.Status.Should().Be(BotStatus.Active, "a bot beneath the tracker's parent may resume it too");
        removed.GetProperty("status").GetString().Should().Be("removed");
        removed.GetProperty("beneath").GetString().Should().Be("remove");
        removed.GetProperty("bots_beneath").EnumerateArray().Select(id => id.GetGuid()).Should().Equal(trackerId);
        (await ReadBot(world, scoutId)).Status.Should().Be(BotStatus.Removed);
        (await ReadBot(world, trackerId)).Status.Should().Be(BotStatus.Removed, "the person chose to remove the bots beneath with it");
        (await AuditAbout(world, trackerId)).Where(entry => entry.Action != "bot.created")
            .Select(entry => (entry.Action, entry.ActorKind, entry.ActorId))
            .Should().Equal(
                ("bot.updated", ActorKind.Bot, world.BotId),
                ("bot.paused", ActorKind.Bot, world.BotId),
                ("bot.resumed", ActorKind.Bot, scoutId),
                ("bot.removed", ActorKind.Bot, world.BotId));
        (await AuditAbout(world, scoutId)).Should().ContainSingle(entry => entry.Action == "bot.removed" && entry.ActorId == world.BotId);
    }

    [Fact]
    public async Task A_bot_cannot_act_on_itself_its_parent_a_sibling_or_a_bot_of_another_space()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout","description":"","instructions":""}""");
        var siblingId = await Add(world, host, world.BotId, """{"name":"Sibling","description":"","instructions":""}""");
        var otherSpaceBot = await BotOfAnotherSpace(world);

        foreach (var target in new[] { world.BotId, siblingId, otherSpaceBot, Guid.CreateVersion7() })
        {
            var change = async () => await Run(world, host, scoutId, "crew.change", $$"""{"bot_id":"{{target}}","name":"Taken"}""");
            var remove = async () => await Run(world, host, scoutId, "crew.remove", $$"""{"bot_id":"{{target}}"}""");
            var beneath = async () => await Run(world, host, scoutId, "crew.add", $$"""{"name":"Hidden","parent_id":"{{target}}"}""");

            (await change.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Be(
                $"There is no bot with the id {target} beneath this bot. A bot can manage only the bots beneath it; crew_list shows them.");
            await remove.Should().ThrowAsync<BuiltinToolException>();
            await beneath.Should().ThrowAsync<BuiltinToolException>();
        }

        var self = async () => await Run(world, host, scoutId, "crew.remove", $$"""{"bot_id":"{{scoutId}}"}""");
        (await self.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().StartWith("A bot cannot change itself");
        (await Run(world, host, scoutId, "crew.list", "{}")).GetProperty("bots").GetArrayLength().Should().Be(0, "the parent and the sibling are not beneath it");
        (await world.Read(db => db.Bots.AsNoTracking().Where(bot => bot.Name == "Taken" || bot.Name == "Hidden" || bot.Status != BotStatus.Active).CountAsync(RunWorld.Token)))
            .Should().Be(0, "nothing was changed, removed, or made");
        (await world.TransactAs(otherSpace, otherPerson, services =>
            services.GetRequiredService<DroverDbContext>().Bots.AsNoTracking().SingleAsync(bot => bot.Id == otherSpaceBot, RunWorld.Token)))
            .Name.Should().Be("Elsewhere");
    }

    [Fact]
    public async Task A_bot_made_by_a_bot_starts_from_the_space_defaults()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await world.SetSpaceSettings(new SpaceSettings
        {
            BotDefaults = new BotDefaults
            {
                ModelConnectionId = world.ConnectionId,
                Model = "space-default-model",
                MemoryEnabled = true,
                SandboxPolicy = SandboxPolicy.Subtree,
                SandboxNetwork = NetworkAccess.Open,
                MaxSteps = 7,
                MaxTokens = 9000,
                MaxDelegations = 1,
            },
        });

        await SetMaker(world, memory: true, SandboxPolicy.Subtree, NetworkAccess.Open, desktop: false, maxSteps: null);

        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var named = await Add(world, host, world.BotId, """{"name":"Named","model":"scripted"}""");

        (await ReadBot(world, scoutId)).Should().Match<Bot>(bot => bot.ModelConnectionId == world.ConnectionId
            && bot.Model == "space-default-model"
            && bot.MemorySettings.Enabled
            && bot.SandboxPolicy == SandboxPolicy.Subtree
            && bot.SandboxSettings.Network == NetworkAccess.Open
            && bot.RunLimits.MaxSteps == 7 && bot.RunLimits.MaxTokens == 9000 && bot.RunLimits.MaxDelegations == 1);
        (await ReadBot(world, named)).Should().Match<Bot>(bot => bot.Model == "scripted" && bot.MemorySettings.Enabled,
            "a model the bot asks for wins, and the rest still comes from the space");
    }

    [Fact]
    public async Task A_bot_made_by_a_stricter_bot_is_held_to_its_maker_and_never_starts_looser()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await world.SetSpaceSettings(new SpaceSettings
        {
            BotDefaults = new BotDefaults
            {
                MemoryEnabled = true,
                SandboxPolicy = SandboxPolicy.Subtree,
                SandboxNetwork = NetworkAccess.Open,
                SandboxDesktop = true,
                MaxSteps = 7,
                MaxTokens = 9000,
            },
        });
        await SetMaker(
            world, memory: false, SandboxPolicy.Private, NetworkAccess.Off, desktop: false,
            maxSteps: 3, maxTokens: 3000);

        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");

        (await ReadBot(world, scoutId)).Should().Match<Bot>(bot => !bot.MemorySettings.Enabled
            && bot.SandboxPolicy == SandboxPolicy.Private
            && bot.SandboxSettings.Network == NetworkAccess.Off
            && !bot.SandboxSettings.Desktop
            && bot.RunLimits.MaxSteps == 3
            && bot.RunLimits.MaxTokens == 3000,
            "each part is the stricter of the space default and the maker");

        await SetMaker(world, memory: false, SandboxPolicy.None, NetworkAccess.Off, desktop: false, maxSteps: null);
        var bare = await Add(world, host, world.BotId, """{"name":"Bare"}""");

        (await ReadBot(world, bare)).Should().Match<Bot>(bot => bot.SandboxPolicy == SandboxPolicy.None
            && bot.SandboxSettings.Network == NetworkAccess.Off && !bot.SandboxSettings.Desktop
            && bot.RunLimits.MaxSteps == 7 && bot.RunLimits.MaxTokens == 9000,
            "a maker with no sandbox makes bots with none and a blank maker limit lets the space default apply");
    }

    [Theory]
    [InlineData("sandbox", SandboxPolicy.Private, null)]
    [InlineData("computer use", SandboxPolicy.Private, "screen")]
    [InlineData("sandbox", SandboxPolicy.None, "shared more widely")]
    public async Task CrewAdd_cannot_request_a_sandbox_looser_than_its_makers(
        string tool, SandboxPolicy makerPolicy, string? refusal)
    {
        var provider = new FakeSandboxProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        await world.SetSpaceSettings(new SpaceSettings
        {
            BotDefaults = new BotDefaults
            {
                SandboxPolicy = SandboxPolicy.Subtree,
                SandboxNetwork = NetworkAccess.Open,
                SandboxDesktop = true,
            },
        });
        await GrantSandboxAndComputer(world, world.BotId);
        await SetMaker(world, memory: false, makerPolicy, NetworkAccess.Off, desktop: false, maxSteps: null);
        var host = world.StartHost();
        var arguments = $$"""{"name":"Worker","tools":["{{tool}}"]}""";

        if (refusal is not null)
        {
            var add = async () => await Add(world, host, world.BotId, arguments);
            (await add.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(refusal);
            (await CountBots(world)).Should().Be(1);
            return;
        }

        var worker = await ReadBot(world, await Add(world, host, world.BotId, arguments));
        worker.SandboxPolicy.Should().Be(SandboxPolicy.Private);
        worker.SandboxSettings.Network.Should().Be(NetworkAccess.Off);
        worker.SandboxSettings.Desktop.Should().BeFalse();
    }

    [Fact]
    public async Task A_bot_made_by_a_bot_starts_with_its_makers_judged_check_ceiling()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await world.SetSpaceSettings(new SpaceSettings { MaxJudgedChecksPerRun = 9 });
        await SetMaker(
            world,
            memory: false,
            SandboxPolicy.None,
            NetworkAccess.Off,
            desktop: false,
            maxSteps: null,
            maxJudgedChecks: 12);
        var host = world.StartHost();

        var spaceHeld = await Add(world, host, world.BotId, """{"name":"SpaceHeld"}""");
        (await ReadBot(world, spaceHeld)).RunLimits.MaxJudgedChecks.Should().Be(9);

        await SetMaker(
            world,
            memory: false,
            SandboxPolicy.None,
            NetworkAccess.Off,
            desktop: false,
            maxSteps: null,
            maxJudgedChecks: 4);
        var makerHeld = await Add(world, host, world.BotId, """{"name":"MakerHeld"}""");
        (await ReadBot(world, makerHeld)).RunLimits.MaxJudgedChecks.Should().Be(4);
    }

    [Fact]
    public async Task A_bot_made_by_a_bot_falls_back_to_its_makers_model_when_the_default_connection_is_gone()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await world.SetSpaceSettings(new SpaceSettings
        {
            BotDefaults = new BotDefaults { ModelConnectionId = Guid.NewGuid(), Model = "gone-model", MemoryEnabled = false },
        });
        var maker = await ReadBot(world, world.BotId);

        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");

        (await ReadBot(world, scoutId)).Should().Match<Bot>(bot => bot.ModelConnectionId == maker.ModelConnectionId && bot.Model == maker.Model);
    }

    [Fact]
    public async Task The_caps_on_the_tree_refuse_a_new_bot_with_the_sentence_a_person_is_shown()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await world.Read(async db =>
        {
            var lead = await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token);
            lead.BuildLimits = new BuildLimits { MaxChildren = 1 };
            var space = await db.Spaces.SingleAsync(found => found.Id == world.SpaceId, RunWorld.Token);
            space.Settings = new SpaceSettings { MaxBotDepth = 1 };
            return true;
        });
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");

        var second = async () => await Run(world, host, world.BotId, "crew.add", """{"name":"Second"}""");
        var tooDeep = async () => await Run(world, host, scoutId, "crew.add", """{"name":"Deep"}""");

        (await second.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Be("Helper may have at most 1 bot directly beneath it, and already has 1.");
        (await tooDeep.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Be("This space allows bots at most 1 level below the top, so Scout cannot have a bot beneath it.");
        (await CountBots(world)).Should().Be(2);
    }

    [Fact]
    public async Task A_run_for_a_member_may_list_the_crew_but_not_change_it()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var member = await world.AddMember(MembershipRole.Member);

        var listed = await Tool(host, "crew.list").Run(Call(world, host, world.BotId, "{}", member), RunWorld.Token);
        var add = async () => await Tool(host, "crew.add").Run(Call(world, host, world.BotId, """{"name":"Mine"}""", member), RunWorld.Token);
        var remove = async () => await Tool(host, "crew.remove").Run(Call(world, host, world.BotId, $$"""{"bot_id":"{{scoutId}}"}""", member), RunWorld.Token);

        listed.GetProperty("bots").GetArrayLength().Should().Be(1);
        (await add.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().StartWith("Only an owner or admin of this space can make or change bots");
        await remove.Should().ThrowAsync<BuiltinToolException>();
        (await CountBots(world)).Should().Be(2);
        (await ReadBot(world, scoutId)).Status.Should().Be(BotStatus.Active);
    }

    [Fact]
    public async Task Removing_a_branch_retires_the_sandbox_of_every_bot_in_it_as_a_persons_remove_does()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var trackerId = await Add(world, host, world.BotId, $$"""{"name":"Tracker","parent_id":"{{scoutId}}"}""");
        await world.Read(async db =>
        {
            foreach (var bot in await db.Bots.Where(bot => bot.Id == scoutId || bot.Id == trackerId).ToListAsync(RunWorld.Token))
            {
                bot.SandboxPolicy = SandboxPolicy.Private;
            }

            return true;
        });
        await host.Services.GetRequiredService<SandboxBroker>().Run(Call(world, host, scoutId, "{}"), null, "true", null, null, RunWorld.Token);
        await host.Services.GetRequiredService<SandboxBroker>().Run(Call(world, host, trackerId, "{}"), null, "true", null, null, RunWorld.Token);

        await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}","beneath":"remove"}""");

        (await world.Read(db => db.Sandboxes.AsNoTracking().Select(sandbox => sandbox.State).ToListAsync(RunWorld.Token)))
            .Should().Equal(SandboxState.Retiring, SandboxState.Retiring);
        (await world.Read(db => db.Bots.AsNoTracking().CountAsync(bot => bot.Status == BotStatus.Removed, RunWorld.Token))).Should().Be(2);
    }

    [Fact]
    public async Task Removing_a_bot_with_bots_beneath_tells_the_model_to_ask_the_person_and_keep_moves_them_up()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var trackerId = await Add(world, host, world.BotId, $$"""{"name":"Tracker","parent_id":"{{scoutId}}"}""");

        var unasked = async () => await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}"}""");
        var refusal = (await unasked.Should().ThrowAsync<BuiltinToolException>()).Which.Message;
        var untouched = await CountBots(world, BotStatus.Removed);
        var kept = await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}","beneath":"keep"}""");

        refusal.Should().Be("Scout has 1 bot directly beneath it. Choose whether they are removed with it or kept and moved up. Ask the person which they want, then call crew_remove again with beneath set to remove or keep.");
        untouched.Should().Be(0, "nothing is removed until the person has chosen");
        Tool(host, "crew.remove").Description.Should().Contain("ask the person");
        kept.GetProperty("beneath").GetString().Should().Be("keep");
        (await ReadBot(world, scoutId)).Status.Should().Be(BotStatus.Removed);
        (await ReadBot(world, trackerId)).Should().Match<Bot>(bot => bot.Status == BotStatus.Active && bot.ParentBotId == world.BotId && bot.Depth == 1);
        (await world.Read(db => db.BotAncestors.AsNoTracking().Where(row => row.DescendantBotId == trackerId)
                .OrderBy(row => row.Distance).Select(row => new { row.AncestorBotId, row.Distance }).ToListAsync(RunWorld.Token)))
            .Should().Equal(new { AncestorBotId = trackerId, Distance = 0 }, new { AncestorBotId = world.BotId, Distance = 1 });
        (await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{trackerId}}"}""")).GetProperty("status").GetString()
            .Should().Be("removed", "a bot with nothing beneath it needs no choice");
    }

    [Fact]
    public async Task Keep_through_the_crew_tool_copies_the_removed_bots_rules_to_the_bots_that_move_up()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var trackerId = await Add(world, host, world.BotId, $$"""{"name":"Tracker","parent_id":"{{scoutId}}"}""");
        var originalId = await world.Read(db =>
        {
            var rule = new BotRule
            {
                BotId = scoutId,
                Name = "Never say the word",
                Enabled = true,
                Checkpoint = RuleCheckpoint.BeforeReply,
                Effect = RuleEffect.Block,
                Conditions = [new RuleCondition { Kind = RuleConditionKind.TextContains, Entries = ["tangerine"] }],
                CreatedByUserId = world.UserId,
            };
            db.BotRules.Add(rule);
            return Task.FromResult(rule.Id);
        });

        await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}","beneath":"keep"}""");

        var copied = await world.Read(db => db.BotRules.AsNoTracking()
            .Where(rule => rule.BotId == trackerId)
            .Select(rule => new { rule.Id, rule.Name, rule.Enabled, rule.CreatedByUserId, rule.Position })
            .ToListAsync(RunWorld.Token));
        copied.Should().ContainSingle();
        copied[0].Id.Should().NotBe(originalId, "the copy is a new row");
        copied[0].Name.Should().Be("Never say the word");
        copied[0].Enabled.Should().BeTrue();
        copied[0].CreatedByUserId.Should().Be(world.UserId);
        copied[0].Position.Should().Be(0);
    }

    [Fact]
    public async Task Making_a_bot_is_refused_at_the_spaces_cap_on_its_bots_and_a_removed_bot_frees_its_place()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await world.Read(async db =>
        {
            (await db.Spaces.SingleAsync(found => found.Id == world.SpaceId, RunWorld.Token)).Settings = new SpaceSettings { MaxBots = 2 };
            return true;
        });
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");

        var full = async () => await Run(world, host, world.BotId, "crew.add", """{"name":"Third"}""");
        (await full.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Be(
            "This space allows at most 2 bots, and already has 2. Remove a bot to make room for another.");
        await Run(world, host, world.BotId, "crew.remove", $$"""{"bot_id":"{{scoutId}}"}""");
        await Add(world, host, world.BotId, """{"name":"Third"}""");

        (await CountBots(world)).Should().Be(3, "the removed bot's row stays");
        (await CountBots(world, BotStatus.Active)).Should().Be(2);
    }

    [Fact]
    public async Task Making_a_bot_always_asks_and_says_what_model_it_will_use_and_which_bot_it_will_go_beneath()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout"}""");
        var tool = Tool(host, "crew.add");

        var beneathScout = await tool.DescribeForApproval!(Call(world, host, world.BotId, $$"""{"name":"Deep","parent_id":"{{scoutId}}"}"""), RunWorld.Token);
        var elsewhere = await tool.DescribeForApproval!(Call(world, host, scoutId, $$"""{"name":"Up","parent_id":"{{world.BotId}}"}"""), RunWorld.Token);

        tool.AlwaysAsks.Should().BeTrue();
        CrewTools.Names.Where(name => Tool(host, name).AlwaysAsks).Should().Equal(["crew.add"], "changing and removing follow their grant");
        beneathScout.Should().Equal(
            new ToolApprovalDetail(ToolApprovalRequested.ModelDetail, "scripted"),
            new ToolApprovalDetail(ToolApprovalRequested.BeneathDetail, "Scout"));
        elsewhere.Should().Equal([new ToolApprovalDetail(ToolApprovalRequested.ModelDetail, "scripted")], "a bot not beneath the caller is not named");
    }

    #endregion

    #region Models And Tools

    [Fact]
    public async Task CrewAdd_with_named_model_sets_matching_connection_and_model()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var secondId = await AddModelConnection(
            world,
            "Research Hub",
            ("atlas-pro-2", "Atlas Pro 2"),
            ("atlas-lite-1", "Atlas Lite 1"));

        var approval = await Tool(host, "crew.add").DescribeForApproval!(
            Call(world, host, world.BotId, """{"name":"Prospector","description":"Researches leads.","instructions":"Investigate.","model":"atlas pro 2"}"""),
            RunWorld.Token);
        var made = await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"Prospector","description":"Researches leads.","instructions":"Investigate.","model":"atlas pro 2"}""");
        var botId = made.GetProperty("id").GetGuid();
        var stored = await ReadBot(world, botId);

        approval.Should().Contain(detail => detail.Name == ToolApprovalRequested.ModelDetail
            && detail.Text.Contains("Atlas Pro 2", StringComparison.Ordinal)
            && detail.Text.Contains("Research Hub", StringComparison.Ordinal));
        stored.ModelConnectionId.Should().Be(secondId);
        stored.Model.Should().Be("atlas-pro-2");
        made.GetProperty("connection_id").GetGuid().Should().Be(secondId);
        made.GetProperty("connection").GetString().Should().Be("Research Hub");
        made.GetProperty("model").GetString().Should().Be("atlas-pro-2");
        made.GetProperty("model_name").GetString().Should().Be("Atlas Pro 2");
    }

    [Fact]
    public async Task CrewAdd_with_unknown_model_returns_closest_matches_and_creates_nothing()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        await AddModelConnection(
            world,
            "Research Hub",
            ("atlas-pro-2", "Atlas Pro 2"),
            ("beacon-fast", "Beacon Fast"));

        var call = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"Prospector","description":"Researches leads.","instructions":"Investigate.","model":"atlas-proo-2"}""");

        var error = (await call.Should().ThrowAsync<BuiltinToolException>()).Which.Message;
        error.Should().Contain("atlas-pro-2");
        error.Should().Contain("Research Hub");
        (await CountBots(world)).Should().Be(1, "an unknown model creates no bot row");
    }

    [Fact]
    public async Task CrewChange_edits_bot_model_and_connection()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""");
        var secondId = await AddModelConnection(
            world,
            "Research Hub",
            ("atlas-pro-2", "Atlas Pro 2"),
            ("beacon-fast", "Beacon Fast"));

        var changed = await Run(
            world,
            host,
            world.BotId,
            "crew.change",
            $$"""{"bot_id":"{{scoutId}}","model":"Beacon Fast","connection":"Research Hub"}""");
        var stored = await ReadBot(world, scoutId);

        stored.ModelConnectionId.Should().Be(secondId);
        stored.Model.Should().Be("beacon-fast");
        changed.GetProperty("connection_id").GetGuid().Should().Be(secondId);
        changed.GetProperty("connection").GetString().Should().Be("Research Hub");
        changed.GetProperty("model").GetString().Should().Be("beacon-fast");
        changed.GetProperty("model_name").GetString().Should().Be("Beacon Fast");
    }

    [Fact]
    public async Task CrewAdd_with_named_tools_grants_requested_tools()
    {
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: AddWebTools);
        await SetGrant(world, world.BotId, WebTools.SearchName, GrantEffect.Allow);
        await SetGrant(world, world.BotId, WebTools.FetchName, GrantEffect.Allow);
        var host = world.StartHost();

        var made = await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"Prospector","description":"Researches companies on the web.","instructions":"Search and read pages.","tools":["web search","page fetch"]}""");
        var botId = made.GetProperty("id").GetGuid();
        var grants = await OwnGrants(world, botId);

        grants.Should().ContainKey(WebTools.SearchName);
        grants.Should().ContainKey(WebTools.FetchName);
        grants[WebTools.SearchName].Should().Match<ToolGrant>(grant => grant.Effect == GrantEffect.Allow
            && grant.GrantedByBotId == world.BotId && grant.GrantedByUserId == world.UserId && !grant.IsDirect);
        grants[WebTools.FetchName].Should().Match<ToolGrant>(grant => grant.Effect == GrantEffect.Allow
            && grant.GrantedByBotId == world.BotId && grant.GrantedByUserId == world.UserId && !grant.IsDirect);
        made.GetProperty("tools").EnumerateArray().Select(item => item.GetString())
            .Should().Contain([WebTools.SearchName, WebTools.FetchName]);
    }

    [Fact]
    public async Task CrewAdd_with_gated_tools_asks_once_and_honors_decision()
    {
        var provider = new FakeSandboxProvider();
        var declineScript = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Operator","description":"Drives a browser.","instructions":"Open pages.","tools":["computer use","sandbox"]}""")],
            [new TextOutput("Understood, I did not create Operator.")]);
        await using (var declinedWorld = await RunWorld.Create(postgres, declineScript, everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        }))
        {
            await GrantSandboxAndComputer(declinedWorld, declinedWorld.BotId);
            await SetMaker(declinedWorld, memory: false, SandboxPolicy.Private, NetworkAccess.Off, desktop: true, maxSteps: null);
            await SetGrant(declinedWorld, declinedWorld.BotId, "crew.add", GrantEffect.Allow);
            declinedWorld.StartHost();

            var runId = await declinedWorld.Post(await declinedWorld.NewThread(), "Create Operator with computer use and sandbox.");
            var waiting = await declinedWorld.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

            waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
            List<ToolApprovalRequested> approvalEvents =
            [
                .. (await declinedWorld.ReadEvents(runId))
                    .Where(stored => stored.Type == RunEventTypes.ToolApprovalRequested)
                    .Select(RunWorld.Data<ToolApprovalRequested>),
            ];
            approvalEvents.Should().ContainSingle("all gated tools are covered by one approval request");
            approvalEvents[0].Details.Should().Contain(detail => detail.Name == ToolApprovalRequested.ToolsDetail
                && detail.Text.Contains("computer.screenshot", StringComparison.Ordinal)
                && detail.Text.Contains("sandbox.run", StringComparison.Ordinal)
                && detail.Text.Contains("desktop sandbox", StringComparison.Ordinal));

            var callId = (await declinedWorld.ReadToolCalls(runId)).Single().Id;
            (await declinedWorld.Decide(callId, approved: false)).Outcome.Should().Be(DecisionOutcome.Recorded);
            var done = await declinedWorld.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

            done.Status.Should().Be(RunStatus.Completed, done.Error?.Message);
            (await CountBots(declinedWorld)).Should().Be(1, "declining cancels creation and grants no gated tools");
        }

        var approveScript = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Operator","description":"Drives a browser.","instructions":"Open pages.","tools":["computer use","sandbox"]}""")],
            [new TextOutput("Operator is ready.")]);
        await using (var approvedWorld = await RunWorld.Create(postgres, approveScript, everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        }))
        {
            await GrantSandboxAndComputer(approvedWorld, approvedWorld.BotId);
            await SetMaker(approvedWorld, memory: false, SandboxPolicy.Private, NetworkAccess.Off, desktop: true, maxSteps: null);
            await SetGrant(approvedWorld, approvedWorld.BotId, "crew.add", GrantEffect.Allow);
            approvedWorld.StartHost();

            var runId = await approvedWorld.Post(await approvedWorld.NewThread(), "Create Operator with computer use and sandbox.");
            var waiting = await approvedWorld.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

            waiting.Status.Should().Be(RunStatus.Waiting, waiting.Error?.Message);
            (await approvedWorld.ReadEvents(runId)).Count(stored => stored.Type == RunEventTypes.ToolApprovalRequested)
                .Should().Be(1, "approving one card covers all requested gated tools");

            var callId = (await approvedWorld.ReadToolCalls(runId)).Single().Id;
            (await approvedWorld.Decide(callId, approved: true)).Outcome.Should().Be(DecisionOutcome.Recorded);
            var done = await approvedWorld.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

            done.Status.Should().Be(RunStatus.Completed, done.Error?.Message);
            var call = (await approvedWorld.ReadToolCalls(runId)).Single();
            call.IsError.Should().BeFalse("the approved call should create its bot: {0}", call.Result);
            var created = await approvedWorld.Read(db => db.Bots.AsNoTracking().SingleAsync(bot => bot.Name == "Operator", RunWorld.Token));
            created.SandboxPolicy.Should().Be(SandboxPolicy.Private);
            created.SandboxSettings.Desktop.Should().BeTrue();
            var grants = await OwnGrants(approvedWorld, created.Id);
            grants.Keys.Should().Contain(SandboxTools.Names);
            grants.Keys.Should().Contain(ComputerTools.Names);
            grants[ComputerTools.HandoverName].Effect.Should().Be(GrantEffect.Ask);
        }
    }

    [Theory]
    [InlineData(false, GrantEffect.Ask, """["computer use"]""")]
    [InlineData(false, GrantEffect.Ask, """["computer use","unknown_tool"]""")]
    [InlineData(false, GrantEffect.Ask, """["unknown_tool","computer use"]""")]
    [InlineData(true, GrantEffect.Ask, """["computer.screenshot"]""")]
    [InlineData(true, GrantEffect.Ask, """["computer.screenshot","unknown_tool"]""")]
    [InlineData(true, GrantEffect.Allow, """["computer.screenshot"]""")]
    public async Task Crew_refuses_tools_that_need_an_unavailable_screen_before_approval(
        bool change, GrantEffect changeGrant, string requested)
    {
        var provider = new FakeSandboxProvider { Capabilities = FakeSandboxProvider.Everything with { Desktop = false } };
        var script = new ScriptedModel();
        await using var world = await RunWorld.Create(postgres, script, everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        await GrantSandboxAndComputer(world, world.BotId);
        await SetMaker(world, memory: false, SandboxPolicy.Private, NetworkAccess.Off, desktop: true, maxSteps: null);
        await SetGrant(world, world.BotId, "crew.add", GrantEffect.Allow);
        await SetGrant(world, world.BotId, "crew.change", changeGrant);
        var host = world.StartHost();
        var tool = change ? "crew_change" : "crew_add";
        var arguments = $$"""
            {"name":"Operator","description":"Uses the screen.","instructions":"Take a picture.","tools":{{requested}}}
            """;

        if (change)
        {
            var target = await Add(world, host, world.BotId, """{"name":"Worker"}""");
            arguments = $$"""{"bot_id":"{{target}}","tools":{{requested}}}""";
        }

        script.Then(
            [new ToolCallOutput("c1", tool, arguments)],
            [new TextOutput("The screen is unavailable.")]);

        var runId = await world.Post(await world.NewThread(), "Give the worker a computer tool.");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var events = await world.ReadEvents(runId);
        events.Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        if (change && changeGrant is GrantEffect.Allow)
        {
            events.Should().Contain(stored => stored.Type == RunEventTypes.ToolStarted);
        }

        var call = (await world.ReadToolCalls(runId)).Should().ContainSingle().Subject;
        call.IsError.Should().BeTrue();
        call.Result!.Value.GetProperty("error").GetString().Should().Contain("This server has no sandboxes with a screen");
        (await CountBots(world)).Should().Be(change ? 2 : 1);
    }

    [Fact]
    public async Task CrewAdd_and_CrewChange_cannot_grant_tool_parent_lacks_right_to_grant()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            AddWebTools(services);
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        world.Server.Offer("send_sms", "Sends a text message.", readOnly: false, """{"sent":true}""");
        await world.Connect("Phone");
        var host = world.StartHost();
        var scoutId = await Add(world, host, world.BotId, """{"name":"Scout","description":"Finds sources.","instructions":"Search."}""");

        // Parent does not have web.search, sandbox.run, or the connected send_sms tool.
        var addWeb = async () => await Run(world, host, world.BotId, "crew.add", """{"name":"Blocked","description":"Test.","instructions":"Test.","tools":["web.search"]}""");
        var changeSandbox = async () => await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{scoutId}}","tools":["sandbox.run"]}""");
        var addMcp = async () => await Run(world, host, world.BotId, "crew.add", """{"name":"BlockedMcp","description":"Test.","instructions":"Test.","tools":["send_sms"]}""");
        var changeMcp = async () => await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{scoutId}}","tools":["send_sms"]}""");
        var addCrew = async () => await Run(world, host, world.BotId, "crew.add", """{"name":"BlockedCrew","description":"Test.","instructions":"Test.","tools":["crew.add"]}""");
        var changeCrew = async () => await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{scoutId}}","tools":["crew.change"]}""");

        (await addWeb.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(WebTools.SearchName);
        (await changeSandbox.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("sandbox.run");
        (await addMcp.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("send_sms");
        (await changeMcp.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("send_sms");
        (await addCrew.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("crew.add");
        (await changeCrew.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("crew.change");

        (await CountBots(world)).Should().Be(2, "disallowed tool requests create no bot");
        var scoutGrants = await OwnGrants(world, scoutId);
        scoutGrants.Keys.Should().NotContain(["sandbox.run", "send_sms", "crew.change"]);
        (await ReadBot(world, scoutId)).SandboxPolicy.Should().Be(SandboxPolicy.None);
    }

    [Theory]
    [InlineData(SandboxPolicy.Subtree, NetworkAccess.Off, false, "shared more widely")]
    [InlineData(SandboxPolicy.Private, NetworkAccess.Open, false, "network access")]
    [InlineData(SandboxPolicy.Private, NetworkAccess.Off, true, "screen")]
    public async Task A_bot_cannot_edit_a_sandbox_above_its_own_ceiling(
        SandboxPolicy policy, NetworkAccess network, bool desktop, string refusal)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(new FakeSandboxProvider());
            services.AddSandboxTools();
        });
        await SetMaker(world, memory: false, SandboxPolicy.Private, NetworkAccess.Off, desktop: false, maxSteps: null);
        var targetId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");

        var result = await world.Transact(async services =>
        {
            var service = services.GetRequiredService<BotService>();
            var view = await service.FindBotView(targetId, RunWorld.Token);
            view.Should().NotBeNull();
            var edit = BotEdit.Keeping(view!) with
            {
                SandboxPolicy = policy,
                SandboxSettings = new() { Network = network, Desktop = desktop },
            };

            return await service.Update(targetId, edit, AuditActor.BotFor(world.BotId, world.UserId), RunWorld.Token);
        });

        result.Problem.Should().Contain(refusal);
        result.Bot.Should().BeNull();
        var stored = await ReadBot(world, targetId);
        stored.SandboxPolicy.Should().Be(SandboxPolicy.None);
        stored.SandboxSettings.Network.Should().Be(NetworkAccess.Off);
        stored.SandboxSettings.Desktop.Should().BeFalse();
    }

    [Fact]
    public async Task CrewChange_refuses_gated_tools_and_applies_non_gated_changes()
    {
        var provider = new FakeSandboxProvider();
        var script = new ScriptedModel();
        await using var world = await RunWorld.Create(postgres, script, everyHost: services =>
        {
            AddWebTools(services);
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        await SetGrant(world, world.BotId, "crew.change", GrantEffect.Allow);
        await SetGrant(world, world.BotId, WebTools.SearchName, GrantEffect.Allow);
        await GrantSandboxAndComputer(world, world.BotId);
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");

        script.Then(
            [new ToolCallOutput("c1", "crew_change", $$"""{"bot_id":"{{scoutId}}","tools":["web.search"]}""")],
            [new ToolCallOutput("c2", "crew_change", $$"""{"bot_id":"{{scoutId}}","tools":["computer use"]}""")],
            [new TextOutput("Updated Scout.")]);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Give Scout web search and computer use.");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        (await OwnGrants(world, scoutId)).Should().ContainKey(WebTools.SearchName);
        (await ReadBot(world, scoutId)).SandboxSettings.Desktop.Should().BeFalse();
        (await world.ReadToolCalls(runId)).Should().ContainSingle(call => call.ModelCallId == "c2" && call.Status == ToolCallStatus.Failed);
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task CrewAdd_cannot_select_disabled_or_unsigned_in_connection_and_reports_unknown_tool()
    {
        var signIn = new FakeModelSignIn(FakeModelSignIn.PlanKind);
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: services =>
            {
                AddWebTools(services);
                services.AddSingleton<IModelSignIn>(signIn);
                services.AddSingleton<IModelClientProvider>(new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.PlanKind));
            });
        await SetGrant(world, world.BotId, WebTools.SearchName, GrantEffect.Allow);
        var host = world.StartHost();
        var disabledId = await AddModelConnection(world, "Disabled Hub", ("off-model", "Off Model"));
        await world.Read(async db =>
        {
            var connection = await db.ModelConnections.SingleAsync(found => found.Id == disabledId, RunWorld.Token);
            connection.Status = ConnectionStatus.Disabled;
            return true;
        });
        await AddSignInModelConnection(world, "Personal Plan", FakeModelSignIn.PlanKind, ("plan-model", "Plan Model"));

        var disabledCall = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"One","description":"Test.","instructions":"Test.","connection":"Disabled Hub","model":"off-model"}""");
        var unsignedCall = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"Two","description":"Test.","instructions":"Test.","connection":"Personal Plan","model":"plan-model"}""");
        var unknownToolCall = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"Three","description":"Test.","instructions":"Test.","tools":["web.serch"]}""");

        (await disabledCall.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("disabled");
        (await unsignedCall.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("Sign in");
        (await unknownToolCall.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(WebTools.SearchName);
        (await CountBots(world)).Should().Be(1);
    }

    [Fact]
    public async Task CrewChange_raising_existing_direct_grant_clears_IsDirect_and_revoking_ancestor_revokes_descendant()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        world.Server.Offer("lookup", "Looks up a record.", readOnly: true, """{"ok":true}""");
        await world.Connect("Directory", TrustLevel.Trusted);
        var host = world.StartHost();
        var lookupTool = await world.Read(db => db.Tools.AsNoTracking().SingleAsync(tool => tool.Name == "lookup", RunWorld.Token));
        await SetGrant(world, world.BotId, "crew.change", GrantEffect.Allow);
        await SetGrant(world, world.BotId, "lookup", GrantEffect.Allow);
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Looks up records.");

        await world.Transact(async services =>
        {
            var change = await services.GetRequiredService<GrantService>()
                .SetGrant(scoutId, lookupTool.Id, GrantEffect.Ask, world.UserId, RunWorld.Token);
            change.Problem.Should().BeNull();
            return true;
        });

        var beforeGrants = await OwnGrants(world, scoutId);
        beforeGrants["lookup"].Should().Match<ToolGrant>(grant => grant.IsDirect && grant.Effect == GrantEffect.Ask);

        await Run(world, host, world.BotId, "crew.change", $$"""{"bot_id":"{{scoutId}}","tools":["lookup"]}""");

        var afterGrants = await OwnGrants(world, scoutId);
        afterGrants["lookup"].Should().Match<ToolGrant>(grant => !grant.IsDirect && grant.Effect == GrantEffect.Allow && grant.GrantedByBotId == world.BotId);

        await world.Revoke("lookup");

        var effective = await world.Transact(services => services.GetRequiredService<ToolRepository>().ListEffectiveGrants(scoutId, RunWorld.Token));
        effective.Should().NotContainKey(lookupTool.Id, "clearing IsDirect means revoking from the ancestor revokes the descendant's access");
    }

    [Fact]
    public async Task CrewAdd_approval_card_matches_created_model_when_connection_is_named_without_model()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var secondId = await AddModelConnection(
            world,
            "Research Hub",
            ("atlas-pro-2", "Atlas Pro 2"),
            ("scripted", "Scripted"));

        var arguments = """{"name":"Prospector","description":"Researches leads.","instructions":"Investigate.","connection":"Research Hub"}""";
        var approval = await Tool(host, "crew.add").DescribeForApproval!(Call(world, host, world.BotId, arguments), RunWorld.Token);
        var made = await Run(world, host, world.BotId, "crew.add", arguments);
        var created = await ReadBot(world, made.GetProperty("id").GetGuid());

        var modelDetail = approval.Should().ContainSingle(detail => detail.Name == ToolApprovalRequested.ModelDetail).Subject;
        modelDetail.Text.Should().Contain("atlas-pro-2");
        modelDetail.Text.Should().NotContain("scripted");
        created.ModelConnectionId.Should().Be(secondId);
        created.Model.Should().Be("atlas-pro-2");
    }

    [Fact]
    public async Task Approval_hooks_for_crew_tools_do_not_mutate_builtin_tool_catalog()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");
        var older = DateTimeOffset.UtcNow.AddHours(-1);
        var recorded = await world.Read(async db =>
        {
            var tool = await db.Tools.SingleAsync(found => found.Name == "time.now", RunWorld.Token);
            tool.LastSeenAt = older;
            await db.SaveChangesAsync(RunWorld.Token);
            return await db.Tools.AsNoTracking()
                .Where(found => found.Name == "time.now")
                .Select(found => found.LastSeenAt)
                .SingleAsync(RunWorld.Token);
        });

        await Tool(host, "crew.add").DescribeForApproval!(
            Call(world, host, world.BotId, """{"name":"ScoutTwo","description":"Finds sources.","instructions":"Search.","tools":["time.now"]}"""),
            RunWorld.Token);
        await Tool(host, "crew.change").DescribeForApproval!(
            Call(world, host, world.BotId, $$"""{"bot_id":"{{scoutId}}","tools":["time.now"]}"""),
            RunWorld.Token);
        await Tool(host, "crew.change").RequiresApprovalForCall!(
            Call(world, host, world.BotId, $$"""{"bot_id":"{{scoutId}}","tools":["time.now"]}"""),
            RunWorld.Token);

        var after = await world.Read(db => db.Tools.AsNoTracking()
            .Where(found => found.Name == "time.now")
            .Select(found => found.LastSeenAt)
            .SingleAsync(RunWorld.Token));
        after.Should().Be(recorded, "read-only approval hooks must not call EnsureBuiltins or update catalog rows");
    }

    [Fact]
    public async Task CrewChange_RequiresApprovalForCall_validates_every_tool_before_asking()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        await SetGrant(world, world.BotId, "crew.change", GrantEffect.Allow);
        await GrantSandboxAndComputer(world, world.BotId);
        var host = world.StartHost();
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");

        var asks = await Tool(host, "crew.change").RequiresApprovalForCall!(
            Call(world, host, world.BotId, $$"""{"bot_id":"{{scoutId}}","tools":["computer use","crew.add"]}"""),
            RunWorld.Token);

        asks.Should().BeFalse("an invalid or disallowed tool anywhere in the list fails fast instead of prompting for approval");
    }

    [Fact]
    public async Task CrewChange_refusal_leaves_target_grants_and_sandbox_untouched()
    {
        var provider = new FakeSandboxProvider();
        var script = new ScriptedModel();
        await using var world = await RunWorld.Create(postgres, script, everyHost: services =>
        {
            services.AddSingleton<ISandboxProvider>(provider);
            services.AddSandboxTools();
        });
        await SetGrant(world, world.BotId, "crew.change", GrantEffect.Allow);
        await GrantSandboxAndComputer(world, world.BotId);
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");

        script.Then(
            [new ToolCallOutput("c1", "crew_change", $$"""{"bot_id":"{{scoutId}}","tools":["computer use"]}""")],
            [new TextOutput("Understood, I left Scout unchanged.")]);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Give Scout computer use.");
        var run = await world.WaitForStatus(runId, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        var scout = await ReadBot(world, scoutId);
        scout.SandboxPolicy.Should().Be(SandboxPolicy.None);
        scout.SandboxSettings.Desktop.Should().BeFalse();
        (await OwnGrants(world, scoutId)).Keys.Should().NotContain(ComputerTools.Names);
    }

    [Fact]
    public async Task CrewAdd_and_CrewChange_refuse_model_connection_from_another_space()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");
        await BotOfAnotherSpace(world);

        var addCall = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            $$"""{"name":"CrossTenant","description":"Test.","instructions":"Test.","connection":"{{otherConnection}}"}""");
        var changeCall = async () => await Run(
            world,
            host,
            world.BotId,
            "crew.change",
            $$"""{"bot_id":"{{scoutId}}","connection":"{{otherConnection}}"}""");

        await addCall.Should().ThrowAsync<BuiltinToolException>();
        await changeCall.Should().ThrowAsync<BuiltinToolException>();
        (await CountBots(world)).Should().Be(2);
        (await ReadBot(world, scoutId)).ModelConnectionId.Should().Be(world.ConnectionId);
    }

    [Fact]
    public async Task CrewAdd_and_CrewChange_refuse_personal_sign_in_connection_for_admin_who_has_not_signed_in()
    {
        var signIn = new FakeModelSignIn(FakeModelSignIn.PlanKind);
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: services =>
            {
                services.AddSingleton<IModelSignIn>(signIn);
                services.AddSingleton<IModelClientProvider>(new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.PlanKind));
            });
        var host = world.StartHost();
        var planConnectionId = await AddSignInModelConnection(world, "Personal Plan", FakeModelSignIn.PlanKind);
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        await world.Read(db =>
        {
            db.ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = planConnectionId,
                Model = "plan-model",
                DisplayName = "Plan Model",
            });
            return Task.FromResult(true);
        });
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Finds sources.");
        var otherAdmin = await world.AddMember(MembershipRole.Admin);

        var ownerMade = await Run(
            world,
            host,
            world.BotId,
            "crew.add",
            """{"name":"SignedInBot","description":"Uses personal plan.","instructions":"Help.","connection":"Personal Plan","model":"plan-model"}""");
        (await ReadBot(world, ownerMade.GetProperty("id").GetGuid())).ModelConnectionId.Should().Be(planConnectionId);

        var otherAdd = async () => await Tool(host, "crew.add").Run(
            Call(world, host, world.BotId, """{"name":"UnsignedBot","description":"Test.","instructions":"Test.","connection":"Personal Plan","model":"plan-model"}""", otherAdmin),
            RunWorld.Token);
        var otherChange = async () => await Tool(host, "crew.change").Run(
            Call(world, host, world.BotId, $$"""{"bot_id":"{{scoutId}}","connection":"Personal Plan","model":"plan-model"}""", otherAdmin),
            RunWorld.Token);

        (await otherAdd.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("Sign in");
        (await otherChange.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("Sign in");
        (await CountBots(world)).Should().Be(3, "unsigned admin creates no bot");
        (await ReadBot(world, scoutId)).Should().Match<Bot>(bot => bot.ModelConnectionId == world.ConnectionId && bot.Model == "scripted");
    }

    [Fact]
    public async Task Child_bot_with_crew_tools_cannot_escalate_or_exceed_ask_ceiling_for_grandchild()
    {
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: AddWebTools);
        await SetGrant(world, world.BotId, WebTools.SearchName, GrantEffect.Allow);
        await SetGrant(world, world.BotId, WebTools.FetchName, GrantEffect.Allow);
        var host = world.StartHost();
        var scoutId = await world.NewBotBeneath(world.BotId, "Scout", "Manages sub-researchers.");
        await SetGrant(world, scoutId, "crew.add", GrantEffect.Allow);
        await SetGrant(world, scoutId, "crew.change", GrantEffect.Allow);
        await SetGrant(world, scoutId, WebTools.FetchName, GrantEffect.Ask);

        var addMissing = async () => await Run(
            world,
            host,
            scoutId,
            "crew.add",
            """{"name":"BlockedGrandchild","description":"Test.","instructions":"Test.","tools":["web.search"]}""");
        (await addMissing.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(WebTools.SearchName);
        (await CountBots(world)).Should().Be(2);

        var grandchildMade = await Run(
            world,
            host,
            scoutId,
            "crew.add",
            """{"name":"Grandchild","description":"Reads pages.","instructions":"Fetch carefully.","tools":["web.fetch"]}""");
        var grandchildId = grandchildMade.GetProperty("id").GetGuid();
        (await OwnGrants(world, grandchildId))[WebTools.FetchName].Effect.Should().Be(GrantEffect.Ask, "grandchild cannot exceed Scout's Ask ceiling");

        var changeMissing = async () => await Run(
            world,
            host,
            scoutId,
            "crew.change",
            $$"""{"bot_id":"{{grandchildId}}","tools":["web.search"]}""");
        (await changeMissing.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain(WebTools.SearchName);
        (await OwnGrants(world, grandchildId)).Should().NotContainKey(WebTools.SearchName);

        await Run(world, host, scoutId, "crew.change", $$"""{"bot_id":"{{grandchildId}}","tools":["web.fetch"]}""");
        (await OwnGrants(world, grandchildId))[WebTools.FetchName].Effect.Should().Be(GrantEffect.Ask, "crew.change cannot raise grandchild above Scout's Ask ceiling");
    }

    #endregion

    #region Private Methods

    private static void UsePolicy(IServiceCollection services, DeploymentPolicy policy) =>
        services.AddSingleton<IOptions<DeploymentPolicyOptions>>(Options.Create(new DeploymentPolicyOptions { Rules = policy }));

    private static BuiltinTool Tool(EngineHost host, string name) =>
        host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == name);

    private static BuiltinToolCall Call(RunWorld world, EngineHost host, Guid botId, string arguments, Guid? asUser = null) =>
        new(
            JsonElement.Parse(arguments),
            botId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, asUser ?? world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { });

    private static Task<JsonElement> Run(RunWorld world, EngineHost host, Guid botId, string tool, string arguments) =>
        Tool(host, tool).Run(Call(world, host, botId, arguments), RunWorld.Token);

    private static async Task<Guid> Add(RunWorld world, EngineHost host, Guid botId, string arguments) =>
        (await Run(world, host, botId, "crew.add", arguments)).GetProperty("id").GetGuid();

    private static Task<bool> SetMaker(
        RunWorld world,
        bool memory,
        SandboxPolicy policy,
        NetworkAccess network,
        bool desktop,
        int? maxSteps,
        int? maxJudgedChecks = null,
        int? maxTokens = null) =>
        world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var maker = await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token);
            maker.MemorySettings = maker.MemorySettings with { Enabled = memory };
            maker.SandboxPolicy = policy;
            maker.SandboxSettings = maker.SandboxSettings with { Network = network, Desktop = desktop };
            maker.RunLimits = maker.RunLimits with
            {
                MaxSteps = maxSteps,
                MaxJudgedChecks = maxJudgedChecks,
                MaxTokens = maxTokens
            };
            return true;
        });

    private static Task<Bot> ReadBot(RunWorld world, Guid botId) =>
        world.Read(db => db.Bots.AsNoTracking().SingleAsync(bot => bot.Id == botId, RunWorld.Token));

    private static Task<int> CountBots(RunWorld world) => world.Read(db => db.Bots.CountAsync(RunWorld.Token));

    private static Task<int> CountBots(RunWorld world, BotStatus status) =>
        world.Read(db => db.Bots.CountAsync(bot => bot.Status == status, RunWorld.Token));

    private static Task<Dictionary<string, ToolGrant>> OwnGrants(RunWorld world, Guid botId) =>
        world.Read(db => db.ToolGrants.AsNoTracking()
            .Where(grant => grant.BotId == botId)
            .Join(db.Tools, grant => grant.ToolId, tool => tool.Id, (grant, tool) => new { tool.Name, Grant = grant })
            .ToDictionaryAsync(entry => entry.Name, entry => entry.Grant, RunWorld.Token));

    private static Task<List<AuditLogEntry>> AuditAbout(RunWorld world, Guid botId) =>
        world.Transact(services => services.GetRequiredService<AuditRepository>().ListEntriesAbout(botId, RunWorld.Token));

    /// <summary>Sets a bot's own grant on a tool, as a person would in the bot editor.</summary>
    private static Task<bool> SetGrant(RunWorld world, Guid botId, string toolName, GrantEffect effect) =>
        world.Read(async db =>
        {
            var tool = await db.Tools.SingleAsync(found => found.Name == toolName, RunWorld.Token);
            var grant = await db.ToolGrants.SingleOrDefaultAsync(found => found.BotId == botId && found.ToolId == tool.Id, RunWorld.Token);

            if (grant is null)
            {
                db.ToolGrants.Add(new ToolGrant { BotId = botId, ToolId = tool.Id, Effect = effect, GrantedByUserId = world.UserId });
            }
            else
            {
                grant.Effect = effect;
            }

            return true;
        });

    /// <summary>A second person's space with one bot, made through the same service.</summary>
    private async Task<Guid> BotOfAnotherSpace(RunWorld world)
    {
        otherSpace = Guid.CreateVersion7();
        otherPerson = Guid.CreateVersion7();
        await world.TransactAs(otherSpace, otherPerson, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Users.Add(new User
            {
                Id = otherPerson,
                UserName = $"user-{otherPerson:N}",
                NormalizedUserName = $"USER-{otherPerson:N}".ToUpperInvariant(),
                Email = $"{otherPerson:N}@example.test",
                NormalizedEmail = $"{otherPerson:N}@EXAMPLE.TEST".ToUpperInvariant(),
                DisplayName = "Someone else",
            });
            db.Spaces.Add(new Space { Id = otherSpace, Kind = SpaceKind.Personal, Name = "Other", Slug = $"other-{otherSpace:N}" });
            db.Memberships.Add(new Membership { UserId = otherPerson, Role = MembershipRole.Owner });
            return Task.FromResult(true);
        });

        otherConnection = await world.TransactAs(otherSpace, otherPerson, async services =>
            (await services.GetRequiredService<ModelConnectionService>()
                .Create(ScriptedModelProvider.ConnectionKind, "Scripted", null, RunWorld.NewModelKey(), "scripted", RunWorld.Token)).Connection!.Id);

        return await world.TransactAs(otherSpace, otherPerson, async services =>
            (await services.GetRequiredService<BotService>()
                .Create(new NewBot("Elsewhere", string.Empty, string.Empty, otherConnection, null, null), AuditActor.Person(otherPerson), RunWorld.Token)).Bot!.Id);
    }

    private static Task<Guid> AddModelConnection(
        RunWorld world,
        string name,
        params (string Model, string DisplayName)[] catalogModels) =>
        world.Transact(async services =>
        {
            var defaultModel = catalogModels.Length > 0 ? catalogModels[0].Model : null;
            var change = await services.GetRequiredService<ModelConnectionService>()
                .Create(ScriptedModelProvider.ConnectionKind, name, null, RunWorld.NewModelKey(), defaultModel, RunWorld.Token);
            change.Problem.Should().BeNull();
            var db = services.GetRequiredService<DroverDbContext>();

            foreach (var (model, displayName) in catalogModels)
            {
                db.ModelCatalog.Add(new ModelCatalogEntry
                {
                    ModelConnectionId = change.Connection!.Id,
                    Model = model,
                    DisplayName = displayName,
                });
            }

            return change.Connection!.Id;
        });

    private static Task<Guid> AddSignInModelConnection(
        RunWorld world,
        string name,
        string kind,
        params (string Model, string DisplayName)[] catalogModels) =>
        world.Read(db =>
        {
            var connection = new ModelConnection
            {
                Name = name,
                Kind = kind,
                AuthKind = ModelAuthKind.SignIn,
                CredentialScope = CredentialScope.PerUser,
                DefaultModel = catalogModels.Length > 0 ? catalogModels[0].Model : null,
                Status = ConnectionStatus.Ready,
            };
            db.ModelConnections.Add(connection);

            foreach (var (model, displayName) in catalogModels)
            {
                db.ModelCatalog.Add(new ModelCatalogEntry
                {
                    ModelConnectionId = connection.Id,
                    Model = model,
                    DisplayName = displayName,
                });
            }

            return Task.FromResult(connection.Id);
        });

    private static async Task GrantSandboxAndComputer(RunWorld world, Guid botId)
    {
        foreach (var tool in SandboxTools.Names.Concat(ComputerTools.Names))
        {
            await SetGrant(world, botId, tool, GrantEffect.Allow);
        }
    }

    private static void AddWebTools(IServiceCollection services)
    {
        services.AddSingleton<IWebSearch>(new EmptySearch());
        services.AddWebSearch();
        services.AddWebFetch(provider => PageClients.Through(OutboundHttp.CreateHandler(
            provider.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules,
            (_, _) => Task.FromResult<IPAddress[]>([IPAddress.Loopback]),
            _ => false,
            followRedirects: false)));
    }

    #endregion

    #region Nested Types

    private sealed class EmptySearch : IWebSearch
    {
        #region Properties

        public string Kind => "empty";

        #endregion

        #region Interface Implementations

        public Task<IReadOnlyList<WebSearchResult>> Search(WebSearchRequest request, CancellationToken cancellationToken) =>
            Task.FromResult<IReadOnlyList<WebSearchResult>>([]);

        #endregion
    }

    #endregion
}
