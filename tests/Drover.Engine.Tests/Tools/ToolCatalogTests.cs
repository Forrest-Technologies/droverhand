namespace Drover.Engine.Tests.Tools;

public sealed class ToolCatalogTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task An_existing_bot_gets_the_new_card_tool_once_and_keeps_a_later_deny()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await world.Read(async db =>
        {
            var tools = db.Tools.Where(tool => tool.Name == ConversationCards.ShowName);
            await db.ToolGrants.Where(grant => tools.Any(tool => tool.Id == grant.ToolId)).ExecuteDeleteAsync(RunWorld.Token);
            return await tools.ExecuteDeleteAsync(RunWorld.Token);
        });

        var toolId = await EnsureCardTool(world);
        var grant = await EffectiveGrant(world, toolId);
        grant.Should().Be(GrantEffect.Allow);

        await world.Grant(ConversationCards.ShowName, GrantEffect.Deny);
        (await EnsureCardTool(world)).Should().Be(toolId);
        (await EffectiveGrant(world, toolId)).Should().Be(GrantEffect.Deny);
    }

    [Fact]
    public async Task A_fourth_card_called_by_the_same_model_reply_is_refused()
    {
        const string Card = """{"kind":"choices","title":"Sample question","choices":["One","Two"]}""";
        var script = new ScriptedModel(
            [
                new ToolCallOutput("first", "conversation_show", Card),
                new ToolCallOutput("second", "conversation_show", Card),
                new ToolCallOutput("third", "conversation_show", Card),
                new ToolCallOutput("fourth", "conversation_show", Card),
            ],
            [new TextOutput("Choose an option.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var run = await world.Post(await world.NewThread(), "Show four cards.");
        await world.WaitForStatus(run, RunStatus.Completed);
        var results = await world.ReadToolCalls(run);

        results.Should().HaveCount(4).And.ContainSingle(call => call.IsError);
        results.Single(call => call.IsError).Result!.Value.GetRawText().Should().Contain("A reply can show at most 3 cards.");
    }

    [Fact]
    public async Task An_existing_bot_in_an_upgraded_space_receives_conversation_show_on_its_next_run_without_opening_grants()
    {
        var script = new ScriptedModel([new TextOutput("Ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await DeleteCardTool(world);
        world.StartHost();

        var run = await world.Post(await world.NewThread(), "Show the current MSFT stock quote.");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered.Should().ContainSingle().Which.Should().Contain(BuiltinTool.ModelName(ConversationCards.ShowName));
        var toolId = await world.Read(db => db.Tools
            .Where(tool => tool.Name == ConversationCards.ShowName)
            .Select(tool => tool.Id)
            .SingleAsync(RunWorld.Token));
        (await EffectiveGrant(world, toolId)).Should().Be(GrantEffect.Allow);
    }

    [Fact]
    public async Task An_existing_bot_denied_conversation_show_is_not_regranted_on_run()
    {
        var script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await world.Grant(ConversationCards.ShowName, GrantEffect.Deny);
        var toolId = await CardToolId(world);
        world.StartHost();
        var thread = await world.NewThread();

        var first = await world.Post(thread, "Show a quote.");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        // Simulate a server upgrade changing the tool definition hash so the sync runs on the next turn.
        await world.Read(db => db.Tools
            .Where(tool => tool.Id == toolId)
            .ExecuteUpdateAsync(set => set.SetProperty(tool => tool.DefinitionHash, "stale-hash"), RunWorld.Token));

        var second = await world.Post(thread, "Show another quote.");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered.Should().HaveCount(2);
        world.Model.ToolsOffered.Should().OnlyContain(offered => !offered.Contains(BuiltinTool.ModelName(ConversationCards.ShowName)));
        world.Model.Requests.Should().OnlyContain(request =>
            !(request.Options.Instructions ?? string.Empty).Contains(ConversationCards.RunGuidance, StringComparison.Ordinal));
        (await EffectiveGrant(world, toolId)).Should().Be(GrantEffect.Deny);
    }

    [Fact]
    public async Task An_existing_bot_whose_conversation_show_grant_was_removed_is_not_regranted_on_run()
    {
        var script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")], [new TextOutput("Three.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var toolId = await CardToolId(world);
        (await EffectiveGrant(world, toolId)).Should().Be(GrantEffect.Allow);

        var removed = await world.Transact(services => services.GetRequiredService<GrantService>()
            .SetGrant(world.BotId, toolId, null, world.UserId, RunWorld.Token));
        removed.Problem.Should().BeNull();
        (await EffectiveGrant(world, toolId)).Should().BeNull();

        world.StartHost();
        var thread = await world.NewThread();

        var first = await world.Post(thread, "First turn.");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var second = await world.Post(thread, "Second turn.");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        await world.Read(db => db.Tools
            .Where(tool => tool.Id == toolId)
            .ExecuteUpdateAsync(set => set.SetProperty(tool => tool.DefinitionHash, "stale-hash"), RunWorld.Token));

        var third = await world.Post(thread, "Third turn after upgrade.");
        (await world.WaitForStatus(third, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        world.Model.ToolsOffered.Should().HaveCount(3);
        world.Model.ToolsOffered.Should().OnlyContain(offered => !offered.Contains(BuiltinTool.ModelName(ConversationCards.ShowName)));
        world.Model.Requests.Should().OnlyContain(request =>
            !(request.Options.Instructions ?? string.Empty).Contains(ConversationCards.RunGuidance, StringComparison.Ordinal));
        (await EffectiveGrant(world, toolId)).Should().BeNull();
    }

    [Fact]
    public async Task A_run_sends_the_updated_builtin_description_and_schema_after_an_upgrade()
    {
        var script = new ScriptedModel([new TextOutput("Ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var staleSchema = JsonElement.Parse("""{"type":"object","properties":{"legacy":{"type":"string"}}}""");
        var toolId = await CardToolId(world);

        await world.Read(async db =>
        {
            var row = await db.Tools.SingleAsync(tool => tool.Id == toolId, RunWorld.Token);
            row.Description = "Old card description.";
            row.InputSchema = staleSchema;
            row.DefinitionHash = "stale-definition-hash";
            return true;
        });

        world.StartHost();
        var run = await world.Post(await world.NewThread(), "Show a quote board.");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var current = ConversationCards.Show(PolicyService.Cards(new DeploymentPolicy()));
        var offered = world.Model.Requests.Should().ContainSingle().Subject.Options.Tools!
            .Single(tool => tool.Name == BuiltinTool.ModelName(ConversationCards.ShowName));
        offered.Description.Should().Be(current.Description);
        offered.Schema.GetProperty("properties").TryGetProperty("legacy", out _).Should().BeFalse();
        offered.Schema.GetProperty("properties").TryGetProperty("figures", out _).Should().BeTrue();
        JsonNode.DeepEquals(JsonNode.Parse(offered.Schema.GetRawText()), JsonNode.Parse(current.InputSchema.GetRawText()))
            .Should().BeTrue();

        var persisted = await world.Read(db => db.Tools.AsNoTracking().SingleAsync(tool => tool.Id == toolId, RunWorld.Token));
        persisted.Description.Should().Be(current.Description);
        persisted.DefinitionHash.Should().Be(current.DefinitionHash);
    }

    [Fact]
    public async Task Two_runs_with_no_catalog_change_do_no_catalog_writes_or_lock_and_an_upgrade_syncs_once()
    {
        var script = new ScriptedModel(
            [new TextOutput("One.")],
            [new TextOutput("Two.")],
            [new TextOutput("Three.")],
            [new TextOutput("Four.")]);
        using var sql = new SqlRecorder();
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost(replaceServices: services => services.AddLogging(logging => logging
            .AddFilter("Microsoft.EntityFrameworkCore.Database.Command", LogLevel.Information)
            .AddProvider(sql)));
        var thread = await world.NewThread();

        var first = await world.Post(thread, "First run.");
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var second = await world.Post(thread, "Second run.");
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        sql.Commands.Should().NotBeEmpty("the recorder must observe queries executed by the run engine");
        sql.CatalogLocks.Should().BeEmpty("unchanged built-ins take no catalog advisory lock on the run hot path");
        sql.CatalogWrites.Should().BeEmpty("unchanged built-ins perform zero writes to tools or tool_grants");

        var toolId = await CardToolId(world);
        await world.Read(db => db.Tools
            .Where(tool => tool.Id == toolId)
            .ExecuteUpdateAsync(set => set.SetProperty(tool => tool.DefinitionHash, "older-catalog-hash"), RunWorld.Token));
        sql.Clear();

        var third = await world.Post(thread, "Third run after catalog hash change.");
        (await world.WaitForStatus(third, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        sql.CatalogLocks.Should().ContainSingle("a changed catalog hash runs the sync once");
        sql.CatalogWrites.Should().NotBeEmpty();

        sql.Clear();

        var fourth = await world.Post(thread, "Fourth run once synced.");
        (await world.WaitForStatus(fourth, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        sql.CatalogLocks.Should().BeEmpty("subsequent runs take no catalog lock again");
        sql.CatalogWrites.Should().BeEmpty("subsequent runs do no catalog writes again");
    }

    [Fact]
    public async Task A_gated_builtin_added_to_the_catalog_is_not_granted_to_existing_bots_by_the_sync()
    {
        var script = new ScriptedModel([new TextOutput("Ready.")]);
        await using var world = await RunWorld.Create(postgres, script);
        var schema = JsonElement.Parse("""{"type":"object","properties":{}}""");
        var alwaysAsksTool = new BuiltinTool(
            "custom.always_asks",
            "Always asks",
            "A consent-gated built-in tool.",
            schema,
            ToolSensitivity.Read,
            (_, _) => Task.FromResult(JsonElement.Parse("{}")))
        {
            AlwaysAsks = true,
        };
        var writeTool = new BuiltinTool(
            "custom.write_tool",
            "Write action",
            "A write built-in tool.",
            schema,
            ToolSensitivity.Write,
            (_, _) => Task.FromResult(JsonElement.Parse("{}")));

        world.StartHost(replaceServices: services =>
        {
            services.AddSingleton(alwaysAsksTool);
            services.AddSingleton(writeTool);
        });

        var run = await world.Post(await world.NewThread(), "Say hello.");
        (await world.WaitForStatus(run, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var added = await world.Read(db => db.Tools.AsNoTracking()
            .Where(tool => tool.Name == alwaysAsksTool.Name || tool.Name == writeTool.Name)
            .ToListAsync(RunWorld.Token));
        added.Should().HaveCount(2, "the sync adds the new built-in rows to the space catalog");

        foreach (var tool in added)
        {
            (await EffectiveGrant(world, tool.Id)).Should().BeNull("gated or write built-ins are never backfilled to existing bots");
        }

        world.Model.ToolsOffered.Should().ContainSingle().Which
            .Should().NotContain(BuiltinTool.ModelName(alwaysAsksTool.Name))
            .And.NotContain(BuiltinTool.ModelName(writeTool.Name));
    }

    #endregion

    #region Private Methods

    private static Task<Guid> CardToolId(RunWorld world) =>
        world.Read(db => db.Tools
            .Where(tool => tool.Name == ConversationCards.ShowName)
            .Select(tool => tool.Id)
            .SingleAsync(RunWorld.Token));

    private static Task<int> DeleteCardTool(RunWorld world) =>
        world.Read(async db =>
        {
            var tools = db.Tools.Where(tool => tool.Name == ConversationCards.ShowName);
            await db.ToolGrants.Where(grant => tools.Any(tool => tool.Id == grant.ToolId)).ExecuteDeleteAsync(RunWorld.Token);
            return await tools.ExecuteDeleteAsync(RunWorld.Token);
        });

    private static Task<Guid> EnsureCardTool(RunWorld world) =>
        world.Transact(async services => (await services.GetRequiredService<ToolCatalog>().EnsureBuiltins(RunWorld.Token))
            .Single(tool => tool.Name == ConversationCards.ShowName).Id);

    private static Task<GrantEffect?> EffectiveGrant(RunWorld world, Guid toolId) =>
        world.Transact(services => services.GetRequiredService<ToolRepository>().FindEffectiveGrant(world.BotId, toolId, RunWorld.Token));

    #endregion

    #region Nested Types

    private sealed class SqlRecorder : ILoggerProvider
    {
        #region Private Fields

        private static readonly string[] catalogWriteMarkers =
        [
            "INSERT INTO tools",
            "INSERT INTO \"tools\"",
            "UPDATE tools",
            "UPDATE \"tools\"",
            "DELETE FROM tools",
            "DELETE FROM \"tools\"",
            "INSERT INTO tool_grants",
            "INSERT INTO \"tool_grants\"",
            "UPDATE tool_grants",
            "UPDATE \"tool_grants\"",
            "DELETE FROM tool_grants",
            "DELETE FROM \"tool_grants\"",
        ];

        private readonly Lock gate = new();

        private readonly List<string> commands = [];

        #endregion

        #region Properties

        public IReadOnlyList<string> Commands
        {
            get
            {
                lock (gate)
                {
                    return [.. commands];
                }
            }
        }

        public IReadOnlyList<string> CatalogLocks =>
            [.. Commands.Where(text => text.Contains("pg_advisory_xact_lock", StringComparison.OrdinalIgnoreCase))];

        public IReadOnlyList<string> CatalogWrites =>
            [.. Commands.Where(IsCatalogWrite)];

        #endregion

        #region Public Methods

        public void Clear()
        {
            lock (gate)
            {
                commands.Clear();
            }
        }

        public ILogger CreateLogger(string categoryName) => new Writer(this, categoryName);

        public void Dispose()
        {
        }

        #endregion

        #region Private Methods

        private static bool IsCatalogWrite(string text) =>
            catalogWriteMarkers.Any(marker => text.Contains(marker, StringComparison.OrdinalIgnoreCase));

        private void Record(string text)
        {
            lock (gate)
            {
                commands.Add(text);
            }
        }

        #endregion

        #region Nested Types

        private sealed class Writer(SqlRecorder owner, string category) : ILogger
        {
            #region Interface Implementations

            public IDisposable? BeginScope<TState>(TState state)
                where TState : notnull => null;

            public bool IsEnabled(LogLevel logLevel) =>
                logLevel >= LogLevel.Information && category == "Microsoft.EntityFrameworkCore.Database.Command";

            public void Log<TState>(
                LogLevel logLevel,
                EventId eventId,
                TState state,
                Exception? exception,
                Func<TState, Exception?, string> formatter)
            {
                if (IsEnabled(logLevel))
                {
                    owner.Record(formatter(state, exception));
                }
            }

            #endregion
        }

        #endregion
    }

    #endregion
}
