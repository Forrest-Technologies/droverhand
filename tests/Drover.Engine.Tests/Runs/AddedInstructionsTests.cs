namespace Drover.Engine.Tests.Runs;

/// <summary>
/// Instructions written once and added to every bot, over PostgreSQL and the real engine: a space's blocks reach
/// every bot's next run after its own and its project's instructions, a person's style comes last and follows them
/// into every space, a bot can be set to ignore the space's blocks, and a handed-off run and a routine take the style
/// of the person they work for. None of it changes the tools a run is offered. One test per acceptance criterion of
/// issue 1432 that the engine decides.
/// </summary>
public sealed class AddedInstructionsTests(PostgresServer postgres)
{
    #region Private Fields

    private const string HouseRules = "Sample house rule: sign every answer with the team name.";

    private const string DraftRule = "Sample draft rule that is switched off.";

    private const string Style = "Sample style: answer in one short paragraph.";

    #endregion

    #region Space Instructions

    [Fact]
    public async Task An_admin_writes_a_space_instruction_once_and_the_next_run_of_every_bot_carries_it()
    {
        var script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var second = await world.NewBotBeneath(null, "Second", "Another bot of the space.");
        world.StartHost();
        await SetBlocks(world, Block("House rules", HouseRules), Block("Draft", DraftRule, enabled: false));

        var first = await world.Post(await world.NewThread(), "Hello.");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var other = await world.Post(await ThreadWith(world, second), "Hello.");
        (await world.WaitForStatus(other, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        foreach (var request in world.Model.Requests)
        {
            request.Options.Instructions.Should().Contain(SpaceInstructionSource.Heading).And.Contain("House rules").And.Contain(HouseRules);
            request.Options.Instructions.Should().NotContain(DraftRule, "a block that is off is given to no bot");
        }

        world.Model.Requests[0].Options.Instructions.Should().StartWith("Answer briefly.");
        world.Model.Requests[1].Options.Instructions.Should().StartWith("You are Second.");

        var applied = (await world.ReadEvents(first)).Where(stored => stored.Type == RunEventTypes.InstructionsApplied).ToList();
        applied.Should().ContainSingle();
        RunWorld.Data<InstructionsApplied>(applied[0]).Should().BeEquivalentTo(new InstructionsApplied(["House rules"], null));
        applied[0].Data.Should().NotContain(HouseRules, "the activity names the blocks and never holds their text");
        RunWorld.Summaries(await world.ReadMessages((await world.ReadRun(first)).ThreadId))
            .Should().NotContain(text => text.Contains(HouseRules, StringComparison.Ordinal), "added instructions are never stored as messages");
    }

    [Fact]
    public async Task The_composed_order_is_bot_then_project_then_space_then_style_and_the_tools_stay_the_same()
    {
        var script = new ScriptedModel([new TextOutput("Before.")], [new TextOutput("After.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var project = await world.Transact(services => services.GetRequiredService<ProjectService>()
            .Create("Weekly", "Sample project rule: ship the weekly note.", AuditActor.Person(world.UserId), RunWorld.Token));
        var thread = await world.Transact(services => services.GetRequiredService<ThreadService>()
            .Create(world.BotId, null, world.UserId, RunWorld.Token, project.Project!.Id));

        var before = await world.Post(thread!.Id, "Start.");
        (await world.WaitForStatus(before, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        await SetBlocks(world, Block("House rules", HouseRules));
        await SetStyle(world, world.UserId, Style);
        var after = await world.Post(thread.Id, "Again.");
        (await world.WaitForStatus(after, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var instructions = world.Model.Requests[1].Options.Instructions!;
        var bot = instructions.IndexOf("Answer briefly.", StringComparison.Ordinal);
        var projectAt = instructions.IndexOf(ProjectInstructionSource.Heading, StringComparison.Ordinal);
        var spaceAt = instructions.IndexOf(SpaceInstructionSource.Heading, StringComparison.Ordinal);
        var styleAt = instructions.IndexOf(PersonStyleSource.Heading, StringComparison.Ordinal);
        bot.Should().Be(0);
        projectAt.Should().BeGreaterThan(bot);
        spaceAt.Should().BeGreaterThan(projectAt);
        styleAt.Should().BeGreaterThan(spaceAt);
        instructions.IndexOf(HouseRules, StringComparison.Ordinal).Should().BeGreaterThan(spaceAt).And.BeLessThan(styleAt);
        instructions.IndexOf(Style, StringComparison.Ordinal).Should().BeGreaterThan(styleAt);
        world.Model.ToolsOffered[1].Should().Equal(world.Model.ToolsOffered[0], "added instructions grant nothing and take nothing away");
    }

    [Fact]
    public async Task A_bot_set_to_ignore_space_instructions_does_not_carry_them_and_still_carries_the_persons_style()
    {
        var script = new ScriptedModel([new TextOutput("Done.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        await SetBlocks(world, Block("House rules", HouseRules));
        await SetStyle(world, world.UserId, Style);
        await world.Read(async db =>
        {
            (await db.Bots.SingleAsync(bot => bot.Id == world.BotId, RunWorld.Token)).IgnoresSpaceInstructions = true;
            return true;
        });

        var runId = await world.Post(await world.NewThread(), "Hello.");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var instructions = world.Model.Requests.Should().ContainSingle().Subject.Options.Instructions;
        instructions.Should().NotContain(SpaceInstructionSource.Heading).And.NotContain(HouseRules);
        instructions.Should().Contain(PersonStyleSource.Heading).And.Contain(Style);
        var applied = (await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.InstructionsApplied);
        RunWorld.Data<InstructionsApplied>(applied).Should().BeEquivalentTo(new InstructionsApplied([], InstructionsApplied.PersonStyle));
    }

    [Fact]
    public async Task A_bot_created_by_another_bot_carries_the_space_instructions_on_its_first_run()
    {
        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "crew_add", """{"name":"Scout","description":"Finds sources.","instructions":"Search carefully."}""")],
            [new TextOutput("Scout is ready.")],
            [new TextOutput("Scout here.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await world.Grant("crew.add", GrantEffect.Allow);
        world.StartHost();
        await SetBlocks(world, Block("House rules", HouseRules));

        var makerRun = await world.Post(await world.NewThread(), "We need someone to find sources.");
        await world.WaitForStatus(makerRun, RunStatus.Waiting, RunStatus.Completed, RunStatus.Failed);
        await world.Decide((await world.ReadToolCalls(makerRun)).Single().Id, approved: true);
        (await world.WaitForStatus(makerRun, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var scout = await world.Read(db => db.Bots.AsNoTracking().SingleAsync(bot => bot.Name == "Scout", RunWorld.Token));
        scout.CreatedByBotId.Should().Be(world.BotId);
        scout.IgnoresSpaceInstructions.Should().BeFalse();

        var firstRun = await world.Post(await ThreadWith(world, scout.Id), "Hello, Scout.");
        (await world.WaitForStatus(firstRun, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var instructions = world.Model.Requests[^1].Options.Instructions;
        instructions.Should().StartWith("Search carefully.");
        instructions.Should().Contain(SpaceInstructionSource.Heading).And.Contain(HouseRules);
    }

    #endregion

    #region Output Style

    [Fact]
    public async Task A_persons_style_reaches_every_bot_that_answers_them_in_two_spaces_and_not_another_person()
    {
        var script = new ScriptedModel([new TextOutput("Mine.")], [new TextOutput("Theirs.")], [new TextOutput("Elsewhere.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var other = await world.AddMember(MembershipRole.Member);
        world.StartHost();
        await SetStyle(world, world.UserId, Style);
        var shared = await world.NewSharedThread();

        var mine = await world.Post(shared, "Mine.");
        (await world.WaitForStatus(mine, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var post = await world.PostRaw(shared, "Theirs.", asUser: other);
        post.Problem.Should().Be(PostProblem.None, post.Detail);
        (await world.WaitForStatus(post.Run!.Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var (secondSpace, secondThread) = await SecondSpaceOf(world);
        var elsewhere = await PostIn(world, secondSpace, secondThread, "Elsewhere.");
        (await FinishedIn(world, secondSpace, elsewhere)).Should().Be(RunStatus.Completed);

        world.Model.Requests[0].Options.Instructions.Should().Contain(PersonStyleSource.Heading).And.Contain(Style);
        world.Model.Requests[1].Options.Instructions.Should().NotContain(PersonStyleSource.Heading, "another person in the same conversation has no style").And.NotContain(Style);
        world.Model.Requests[2].Options.Instructions.Should().Contain(PersonStyleSource.Heading).And.Contain(Style);
        world.Model.Requests[2].Options.Instructions.Should().StartWith("You are Elsewhere.", "the style follows the person into another space's bot");
    }

    [Fact]
    public async Task A_space_default_style_applies_to_a_member_with_none_and_clearing_a_style_turns_it_off()
    {
        var script = new ScriptedModel([new TextOutput("Default.")], [new TextOutput("Own.")], [new TextOutput("Cleared.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var change = await world.Transact(services => services.GetRequiredService<InstructionService>().SetSpaceInstructions(
            world.SpaceId, new SetSpaceInstructionsRequest(null, "Sample default style: use bullet points."), AuditActor.Person(world.UserId), RunWorld.Token));
        change.Problem.Should().BeNull();
        var thread = await world.NewThread();

        var first = await world.Post(thread, "One.");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        await SetStyle(world, world.UserId, Style);
        var second = await world.Post(thread, "Two.");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        await SetStyle(world, world.UserId, "  ");
        await world.Transact(services => services.GetRequiredService<InstructionService>().SetSpaceInstructions(
            world.SpaceId, new SetSpaceInstructionsRequest(null, string.Empty), AuditActor.Person(world.UserId), RunWorld.Token));
        var third = await world.Post(thread, "Three.");
        (await world.WaitForStatus(third, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.Requests[0].Options.Instructions.Should().Contain("Sample default style: use bullet points.");
        world.Model.Requests[1].Options.Instructions.Should().Contain(Style).And.NotContain("Sample default style", "a person's own style replaces the default");
        world.Model.Requests[2].Options.Instructions.Should().NotContain(PersonStyleSource.Heading, "a cleared style and an empty default give none");
        var events = await world.ReadEvents(first);
        RunWorld.Data<InstructionsApplied>(events.Single(stored => stored.Type == RunEventTypes.InstructionsApplied))
            .Style.Should().Be(InstructionsApplied.SpaceStyle);
    }

    [Fact]
    public async Task A_handed_off_run_uses_the_style_of_the_person_the_tree_works_for()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var childId = await world.NewBotBeneath(world.BotId, "Finder", "Looks things up.");
        await world.Grant(DelegateTool.Name, GrantEffect.Allow);
        world.Script.Then(
            [new ToolCallOutput("d1", DelegateTool.Name, JsonSerializer.Serialize(new { bot_id = childId, task = "Find the answer." }))],
            [new TextOutput("The answer is 42.")],
            [new TextOutput("Finder says 42.")]);
        world.StartHost();
        await SetBlocks(world, Block("House rules", HouseRules));
        await SetStyle(world, world.UserId, Style);

        var rootId = await world.Post(await world.NewThread(), "Ask Finder.");
        (await world.WaitForStatus(rootId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var child = (await world.ReadTree(rootId)).Single(run => run.Id != rootId);
        child.PrincipalUserId.Should().Be(world.UserId);
        var childRequest = world.Model.Requests[1];
        childRequest.Options.Instructions.Should().StartWith("You are Finder.");
        childRequest.Options.Instructions.Should().Contain(HouseRules).And.Contain(PersonStyleSource.Heading).And.Contain(Style);
        var applied = (await world.ReadEvents(rootId)).Where(stored => stored.Type == RunEventTypes.InstructionsApplied && stored.RunId == child.Id);
        RunWorld.Data<InstructionsApplied>(applied.Single()).Should().BeEquivalentTo(new InstructionsApplied(["House rules"], InstructionsApplied.PersonStyle));
    }

    [Fact]
    public async Task A_routine_uses_its_owners_style()
    {
        var script = new ScriptedModel([new TextOutput("Brief.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var owner = await world.AddMember(MembershipRole.Admin);
        var host = world.StartHost();
        await SetStyle(world, world.UserId, "Sample style of somebody else.");
        await SetStyle(world, owner, Style);
        var created = await world.TransactAs(world.SpaceId, owner, services => services.GetRequiredService<ScheduleService>()
            .Create(world.BotId, new ScheduleEdit("0 9 * * *", "UTC", "Brief me.", ScheduleThreadMode.NewThread, true), owner, RunWorld.Token));
        created.Problem.Should().BeNull();
        await world.Read(db => db.BotSchedules.ExecuteUpdateAsync(
            set => set.SetProperty(schedule => schedule.NextRunAt, DateTimeOffset.UtcNow.AddMinutes(-1)), RunWorld.Token));

        (await host.Services.GetRequiredService<ScheduleRunner>().SendDue(RunWorld.Token)).Should().Be(1);
        var run = await world.TransactAs(world.SpaceId, owner, services => services.GetRequiredService<DroverDbContext>().Runs.AsNoTracking()
            .SingleAsync(found => found.Trigger == RunTrigger.Schedule, RunWorld.Token));
        await world.WaitForStatus(run.Id, RunStatus.Completed, RunStatus.Failed);

        run.PrincipalUserId.Should().Be(owner);
        var instructions = world.Model.Requests.Should().ContainSingle().Subject.Options.Instructions;
        instructions.Should().Contain(Style).And.NotContain("Sample style of somebody else.");
    }

    #endregion

    #region Private Methods

    private static SpaceInstructionBlock Block(string name, string text, bool enabled = true) => new(null, name, text, enabled);

    private static async Task SetBlocks(RunWorld world, params SpaceInstructionBlock[] blocks)
    {
        var change = await world.Transact(services => services.GetRequiredService<InstructionService>().SetSpaceInstructions(
            world.SpaceId, new SetSpaceInstructionsRequest(blocks), AuditActor.Person(world.UserId), RunWorld.Token));
        change.Problem.Should().BeNull();
    }

    private static async Task SetStyle(RunWorld world, Guid userId, string style) =>
        (await world.WithServiceAs<InstructionService, string?>(userId, service => service.SetOutputStyle(userId, style, RunWorld.Token)))
            .Should().BeNull();

    private static async Task<Guid> ThreadWith(RunWorld world, Guid botId) =>
        (await world.Transact(services => services.GetRequiredService<ThreadService>().Create(botId, null, world.UserId, RunWorld.Token)))!.Id;

    /// <summary>A second space the world's person owns, with a bot of its own and a conversation with it.</summary>
    private static async Task<(Guid Space, Guid Thread)> SecondSpaceOf(RunWorld world)
    {
        var spaceId = Guid.CreateVersion7();
        await world.TransactAs(spaceId, world.UserId, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Spaces.Add(new Space { Id = spaceId, Kind = SpaceKind.Shared, Name = "Sample team", Slug = $"team-{spaceId:N}" });
            db.Memberships.Add(new Membership { UserId = world.UserId, Role = MembershipRole.Owner });
            return Task.FromResult(true);
        });
        var connection = await world.TransactAs(spaceId, world.UserId, async services =>
        {
            var change = await services.GetRequiredService<ModelConnectionService>()
                .Create(ScriptedModelProvider.ConnectionKind, "Scripted", null, world.ModelKey, "scripted", RunWorld.Token);
            services.GetRequiredService<DroverDbContext>().ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = change.Connection!.Id,
                Model = "scripted",
                DisplayName = "Scripted",
            });
            return change.Connection.Id;
        });
        var botId = await world.TransactAs(spaceId, world.UserId, async services =>
            (await services.GetRequiredService<BotService>().Create(
                new NewBot("Elsewhere", string.Empty, "You are Elsewhere.", connection, null, null), AuditActor.Person(world.UserId), RunWorld.Token)).Bot!.Id);
        var thread = await world.TransactAs(spaceId, world.UserId, services =>
            services.GetRequiredService<ThreadService>().Create(botId, null, world.UserId, RunWorld.Token));
        return (spaceId, thread!.Id);
    }

    private static async Task<RunStatus> FinishedIn(RunWorld world, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await world.TransactAs(spaceId, world.UserId, services => services.GetRequiredService<DroverDbContext>().Runs
                .AsNoTracking().SingleAsync(found => found.Id == runId, RunWorld.Token));

            if (run.Status is RunStatus.Completed or RunStatus.Failed)
            {
                return run.Status;
            }

            (watch.Elapsed < TimeSpan.FromSeconds(30)).Should().BeTrue($"run {runId} should finish; it is {run.Status}");
            await Task.Delay(25, RunWorld.Token);
        }
    }

    private static async Task<Guid> PostIn(RunWorld world, Guid spaceId, Guid threadId, string text)
    {
        await using var scope = world.Hosts[0].Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, world.UserId);
        var post = await scope.ServiceProvider.GetRequiredService<RunService>()
            .PostMessage(threadId, text, [], true, world.UserId, RunWorld.Token);
        post.Problem.Should().Be(PostProblem.None, post.Detail);
        return post.Run!.Id;
    }

    #endregion
}
