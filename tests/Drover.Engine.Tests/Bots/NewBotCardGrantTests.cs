namespace Drover.Engine.Tests.Bots;

/// <summary>
/// A bot made beneath a parent while the space's catalog is still being seeded gets the card tool like every other
/// bot, so the card tool is offered on its very first run.
/// </summary>
public sealed class NewBotCardGrantTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task New_child_bot_receives_conversation_show_grant_when_builtins_are_seeded_during_creation()
    {
        var script = new ScriptedModel([new TextOutput("Ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        await world.Read(async db =>
        {
            var tools = db.Tools.Where(tool => tool.Name == ConversationCards.ShowName);
            await db.ToolGrants.Where(grant => tools.Any(tool => tool.Id == grant.ToolId)).ExecuteDeleteAsync(RunWorld.Token);
            return await tools.ExecuteDeleteAsync(RunWorld.Token);
        });

        var childId = await world.NewBotBeneath(world.BotId, "Prospector");

        var toolId = await world.Read(db => db.Tools
            .Where(tool => tool.Name == ConversationCards.ShowName)
            .Select(tool => (Guid?)tool.Id)
            .SingleOrDefaultAsync(RunWorld.Token));
        toolId.Should().NotBeNull("creating the child seeds the card tool again");

        var grant = await world.Transact(services => services.GetRequiredService<ToolRepository>()
            .FindEffectiveGrant(childId, toolId!.Value, RunWorld.Token));
        grant.Should().Be(GrantEffect.Allow);

        var threadId = (await world.Transact(services => services.GetRequiredService<ThreadService>()
            .Create(childId, null, world.UserId, RunWorld.Token)))!.Id;
        var runId = await world.Post(threadId, "Say hello.");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered[0].Should().Contain(BuiltinTool.ModelName(ConversationCards.ShowName));
    }

    [Fact]
    public async Task Creating_two_bots_in_a_row_in_a_fresh_space_grants_each_default_tool_once()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var freshSpaceId = Guid.CreateVersion7();

        await world.TransactAs(freshSpaceId, world.UserId, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.Spaces.Add(new Space
            {
                Id = freshSpaceId,
                Kind = SpaceKind.Personal,
                Name = "Fresh",
                Slug = $"fresh-{freshSpaceId:N}",
            });
            db.Memberships.Add(new Membership { UserId = world.UserId, Role = MembershipRole.Owner });
            return Task.FromResult(true);
        });

        var connectionId = await world.TransactAs(freshSpaceId, world.UserId, async services =>
        {
            var connection = await services.GetRequiredService<ModelConnectionService>()
                .Create(ScriptedModelProvider.ConnectionKind, "Scripted", null, world.ModelKey, "scripted", RunWorld.Token);
            connection.Problem.Should().BeNull();
            return connection.Connection!.Id;
        });

        var firstId = await world.TransactAs(freshSpaceId, world.UserId, async services =>
        {
            var change = await services.GetRequiredService<BotService>().Create(
                new NewBot("First", string.Empty, "You are First.", connectionId, null, null),
                AuditActor.Person(world.UserId),
                RunWorld.Token);
            change.Problem.Should().BeNull();
            return change.Bot!.Id;
        });

        var secondId = await world.TransactAs(freshSpaceId, world.UserId, async services =>
        {
            var change = await services.GetRequiredService<BotService>().Create(
                new NewBot("Second", string.Empty, "You are Second.", connectionId, null, firstId),
                AuditActor.Person(world.UserId),
                RunWorld.Token);
            change.Problem.Should().BeNull();
            return change.Bot!.Id;
        });

        var cardToolId = await world.TransactAs(freshSpaceId, world.UserId, services =>
            services.GetRequiredService<DroverDbContext>().Tools
                .Where(tool => tool.Name == ConversationCards.ShowName)
                .Select(tool => tool.Id)
                .SingleAsync(RunWorld.Token));

        var firstGrant = await world.TransactAs(freshSpaceId, world.UserId, services =>
            services.GetRequiredService<ToolRepository>().FindEffectiveGrant(firstId, cardToolId, RunWorld.Token));
        var secondGrant = await world.TransactAs(freshSpaceId, world.UserId, services =>
            services.GetRequiredService<ToolRepository>().FindEffectiveGrant(secondId, cardToolId, RunWorld.Token));

        firstGrant.Should().Be(GrantEffect.Allow);
        secondGrant.Should().Be(GrantEffect.Allow);
    }

    [Fact]
    public async Task A_failed_bot_creation_releases_its_locks_so_the_next_creation_succeeds_without_waiting()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await world.Read(async db =>
        {
            var tools = db.Tools.Where(tool => tool.Name == ConversationCards.ShowName);
            await db.ToolGrants.Where(grant => tools.Any(tool => tool.Id == grant.ToolId)).ExecuteDeleteAsync(RunWorld.Token);
            return await tools.ExecuteDeleteAsync(RunWorld.Token);
        });

        var failed = () => world.Transact<Guid>(async services =>
        {
            var request = new NewBot("Aborted", string.Empty, "Never saved.", world.ConnectionId, null, world.BotId)
            {
                RequestId = Guid.CreateVersion7(),
            };
            var change = await services.GetRequiredService<BotService>()
                .Create(request, AuditActor.Person(world.UserId), RunWorld.Token);
            change.Problem.Should().BeNull();
            throw new InvalidOperationException("Simulated failure during bot creation.");
        });

        await failed.Should().ThrowAsync<InvalidOperationException>();

        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(RunWorld.Token);
        timeout.CancelAfter(TimeSpan.FromSeconds(5));
        var recoveredId = await world.Transact(async services =>
        {
            var request = new NewBot("Recovered", string.Empty, "Saved after rollback.", world.ConnectionId, null, world.BotId)
            {
                RequestId = Guid.CreateVersion7(),
            };
            var change = await services.GetRequiredService<BotService>()
                .Create(request, AuditActor.Person(world.UserId), timeout.Token);
            change.Problem.Should().BeNull();
            return change.Bot!.Id;
        });

        var abortedExists = await world.Read(db => db.Bots.AnyAsync(bot => bot.Name == "Aborted", RunWorld.Token));
        abortedExists.Should().BeFalse("the aborted transaction rolled back");

        var cardToolId = await world.Read(db => db.Tools
            .Where(tool => tool.Name == ConversationCards.ShowName)
            .Select(tool => tool.Id)
            .SingleAsync(RunWorld.Token));
        var grant = await world.Transact(services => services.GetRequiredService<ToolRepository>()
            .FindEffectiveGrant(recoveredId, cardToolId, RunWorld.Token));
        grant.Should().Be(GrantEffect.Allow);
    }

    [Fact]
    public async Task Adding_the_same_tool_grant_twice_in_one_context_still_throws()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var cardToolId = await world.Read(db => db.Tools
            .Where(tool => tool.Name == ConversationCards.ShowName)
            .Select(tool => tool.Id)
            .SingleAsync(RunWorld.Token));

        var duplicate = () => world.Transact(services =>
        {
            var tools = services.GetRequiredService<ToolRepository>();
            tools.Add(new ToolGrant { BotId = world.BotId, ToolId = cardToolId, Effect = GrantEffect.Allow });
            tools.Add(new ToolGrant { BotId = world.BotId, ToolId = cardToolId, Effect = GrantEffect.Ask });
            return Task.FromResult(true);
        });

        await duplicate.Should().ThrowAsync<InvalidOperationException>();
    }

    #endregion
}
