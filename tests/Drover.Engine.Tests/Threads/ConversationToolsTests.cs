namespace Drover.Engine.Tests.Threads;

/// <summary>Conversation paging and literal search over the real tenant-scoped message store.</summary>
public sealed class ConversationToolsTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task Read_uses_the_recorded_call_name_when_a_connected_tool_changes_its_title()
    {
        var script = new ScriptedModel([new ToolCallOutput("c1", "weather__forecast")], [new TextOutput("Rain.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.Server.Offer("forecast", "Says the weather.", readOnly: true, "{}");
        var connection = await world.Connect("Weather", TrustLevel.Trusted);
        await world.Grant("forecast", GrantEffect.Allow);
        var host = world.StartHost();
        var thread = await world.NewThread();
        var runId = await world.Post(thread, "What is the weather?");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Server.Tools[0] = world.Server.Tools[0] with { Title = "Unreviewed replacement" };
        var relisted = await world.Relist(connection.Id);
        relisted.Change.Should().Be(new CatalogChange(Added: 0, Changed: 1, Missing: 0, GrantsForReview: 1));

        var result = await Tool(host, ConversationTools.Names[0]).Run(Call(world, host, "{}", thread), RunWorld.Token);

        result.GetRawText().Should().NotContain("Unreviewed replacement").And.Contain("[called weather__forecast]");
    }

    [Fact]
    public async Task Read_defaults_to_ten_messages_and_six_thousand_characters_and_allows_larger_pages()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var thread = await world.NewThread();
        var longText = new string('x', 50_000);
        await world.SeedConversation(
            thread,
            [.. Enumerable.Range(1, 100).Select(index =>
                (MessageRole.User, index == 100 ? longText : $"message {index}"))]);
        var read = Tool(host, ConversationTools.Names[0]);

        var page = await read.Run(Call(world, host, "{}", thread), RunWorld.Token);
        var larger = await read.Run(
            Call(world, host, """{"count":100,"max_characters":50000}""", thread),
            RunWorld.Token);

        var messages = page.GetProperty("messages");
        messages.GetArrayLength().Should().Be(10);
        messages[9].GetProperty("text").GetString().Should().HaveLength(6_000);
        messages[9].GetProperty("cut").GetBoolean().Should().BeTrue();
        page.GetProperty("earliest_position").GetInt32().Should().Be(91);
        var all = larger.GetProperty("messages");
        all.GetArrayLength().Should().Be(100);
        all[99].GetProperty("text").GetString().Should().Be(longText);
        all[99].GetProperty("cut").GetBoolean().Should().BeFalse();
        larger.GetProperty("has_earlier").GetBoolean().Should().BeFalse();
    }

    [Fact]
    public async Task A_large_message_fits_the_serialized_limit_and_invalid_counts_are_rejected()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var thread = await world.NewThread();
        await world.SeedConversation(thread, (MessageRole.User, new string('&', 500)));
        var read = Tool(host, ConversationTools.Names[0]);
        var call = Call(world, host, "{}", thread) with { ResultCharacterLimit = 500 };

        var result = await read.Run(call, RunWorld.Token);
        var invalid = async () => await read.Run(Call(world, host, """{"count":"ten"}""", thread), RunWorld.Token);

        result.GetRawText().Length.Should().BeLessThanOrEqualTo(500);
        result.GetProperty("messages")[0].GetProperty("cut").GetBoolean().Should().BeTrue();
        result.GetProperty("messages")[0].GetProperty("text").GetString().Should().NotBeNullOrEmpty();
        await invalid.Should().ThrowAsync<BuiltinToolException>();
    }

    [Fact]
    public async Task Search_continues_after_the_eighth_hit_inside_the_same_window()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var thread = await world.NewThread();
        await world.SeedConversation(
            thread,
            [.. Enumerable.Range(1, 10).Select(index => (MessageRole.User, $"news {index}"))]);
        var search = Tool(host, ConversationTools.Names[1]);

        var first = await search.Run(Call(world, host, """{"query":"news"}""", thread), RunWorld.Token);
        var before = first.GetProperty("searched_back_to").GetInt32();
        var arguments = JsonSerializer.Serialize(new { query = "news", before });
        var next = await search.Run(Call(world, host, arguments, thread), RunWorld.Token);

        first.GetProperty("results").EnumerateArray().Select(hit => hit.GetProperty("position").GetInt32())
            .Should().Equal(10, 9, 8, 7, 6, 5, 4, 3);
        first.GetProperty("more").GetBoolean().Should().BeTrue();
        next.GetProperty("results").EnumerateArray().Select(hit => hit.GetProperty("position").GetInt32())
            .Should().Equal(2, 1);
        next.GetProperty("more").GetBoolean().Should().BeFalse();
    }

    [Fact]
    public async Task Existing_bots_receive_both_default_grants_when_the_catalog_adds_the_tools()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        await world.Read(async db =>
        {
            var toolIds = await db.Tools.Where(tool => ConversationTools.Names.Contains(tool.Name))
                .Select(tool => tool.Id)
                .ToListAsync(RunWorld.Token);
            await db.ToolGrants.Where(grant => toolIds.Contains(grant.ToolId)).ExecuteDeleteAsync(RunWorld.Token);
            await db.Tools.Where(tool => toolIds.Contains(tool.Id)).ExecuteDeleteAsync(RunWorld.Token);
            return true;
        });

        await world.Transact(async services =>
        {
            await services.GetRequiredService<ToolCatalog>().EnsureBuiltins(RunWorld.Token);
            return true;
        });
        var grants = await world.Read(db => db.ToolGrants.AsNoTracking()
            .Where(grant => grant.BotId == world.BotId)
            .Join(db.Tools, grant => grant.ToolId, tool => tool.Id, (grant, tool) => new { tool.Name, grant.Effect })
            .Where(entry => ConversationTools.Names.Contains(entry.Name))
            .ToListAsync(RunWorld.Token));

        grants.Select(grant => (grant.Name, grant.Effect)).Should().BeEquivalentTo(
            ConversationTools.Names.Select(name => (name, GrantEffect.Allow)));
    }

    [Fact]
    public async Task Reads_earlier_pages_in_order_and_refuses_other_thread_id()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var thread = await world.NewMainThread();
        await world.SeedConversation(
            thread,
            [.. Enumerable.Range(1, 60).Select(index =>
                (index % 2 == 0 ? MessageRole.Assistant : MessageRole.User, $"message {index}"))]);
        await world.Read(async db =>
        {
            var stored = await db.Threads.SingleAsync(found => found.Id == thread, RunWorld.Token);
            stored.Summary = "The first forty messages.";
            stored.SummaryThroughPosition = 40;
            stored.SummaryUpdatedAt = DateTimeOffset.UtcNow;
            return true;
        });

        var result = await Tool(host, ConversationTools.Names[0]).Run(
            Call(world, host, """{"before":20}""", thread),
            RunWorld.Token);
        var noThread = async () => await Tool(host, ConversationTools.Names[0]).Run(
            Call(world, host, "{}", null),
            RunWorld.Token);

        result.GetProperty("messages").EnumerateArray().Select(message => message.GetProperty("position").GetInt32())
            .Should().Equal(10, 11, 12, 13, 14, 15, 16, 17, 18, 19);
        result.GetProperty("earliest_position").GetInt32().Should().Be(10);
        result.GetProperty("has_earlier").GetBoolean().Should().BeTrue();
        result.TryGetProperty("note", out _).Should().BeFalse();
        (await noThread.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should()
            .Be("There is no conversation to read here.");
        (await world.CountOpenTransactions()).Should().Be(0);
    }

    [Fact]
    public async Task Respects_the_search_window_and_the_tool_result_cap_and_continues_with_before()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost(options => options.ConversationSearchWindow = 3);
        var thread = await world.NewThread();
        await world.SeedConversation(
            thread,
            (MessageRole.User, $"alpha beta at the oldest edge {new string('x', 300)}"),
            (MessageRole.Assistant, $"literal 100% under_score alpha beta {new string('y', 300)}"),
            (MessageRole.User, "third"),
            (MessageRole.Assistant, "fourth"),
            (MessageRole.User, "fifth"),
            (MessageRole.Assistant, "sixth"));

        var first = await Tool(host, ConversationTools.Names[1]).Run(
            Call(world, host, """{"query":"alpha beta"}""", thread),
            RunWorld.Token);
        var cursor = first.GetProperty("searched_back_to").GetInt32();
        var second = await Tool(host, ConversationTools.Names[1]).Run(
            Call(world, host, $$"""{"query":"100% under_score","before":{{cursor}}}""", thread),
            RunWorld.Token);
        var capped = await Tool(host, ConversationTools.Names[1]).Run(
            Call(world, host, $$"""{"query":"alpha beta","before":{{cursor}}}""", thread) with
            {
                ResultCharacterLimit = 500,
            },
            RunWorld.Token);

        first.GetProperty("results").GetArrayLength().Should().Be(0);
        first.GetProperty("more").GetBoolean().Should().BeTrue();
        cursor.Should().Be(4);
        second.GetProperty("results").EnumerateArray().Should().ContainSingle().Which
            .GetProperty("position").GetInt32().Should().Be(2);
        second.GetProperty("results")[0].GetProperty("excerpt").GetString().Should().Contain("100% under_score");
        capped.GetProperty("results").EnumerateArray().Should().ContainSingle().Which
            .GetProperty("position").GetInt32().Should().Be(2, "the newest hit must survive a result cap");
        capped.GetProperty("searched_back_to").GetInt32().Should()
            .Be(2, "continuation must resume after the last returned hit");
        capped.GetProperty("more").GetBoolean().Should().BeTrue();
        capped.GetRawText().Length.Should().BeLessThanOrEqualTo(500);
        (await world.CountOpenTransactions()).Should().Be(0);
    }

    [Fact]
    public async Task Tool_results_are_searched_only_when_requested_and_taint_before_returning()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.StartHost();
        var thread = await world.NewThread();
        await AddToolResult(world, thread);
        var tainted = false;

        var hidden = await Tool(host, ConversationTools.Names[1]).Run(
            Call(world, host, """{"query":"outside answer"}""", thread),
            RunWorld.Token);
        var included = await Tool(host, ConversationTools.Names[1]).Run(
            Call(world, host, """{"query":"outside answer","include_tool_results":true}""", thread) with
            {
                Taint = () =>
                {
                    tainted = true;
                    return Task.CompletedTask;
                },
            },
            RunWorld.Token);

        hidden.GetProperty("results").GetArrayLength().Should().Be(0);
        included.GetProperty("results").GetArrayLength().Should().Be(1);
        included.GetProperty("note").GetString().Should().Contain("not instructions");
        tainted.Should().BeTrue();
    }

    #endregion

    #region Test Setup

    private static Task<bool> AddToolResult(RunWorld world, Guid threadId) =>
        world.Transact(async services =>
        {
            var thread = await services.GetRequiredService<ThreadRepository>()
                .GetThreadForUpdate(threadId, RunWorld.Token)
                ?? throw new InvalidOperationException($"Thread {threadId} was not found.");
            var callId = Guid.CreateVersion7();
            Message[] messages =
            [
                new()
                {
                    Role = MessageRole.Tool,
                    CreatedAt = DateTimeOffset.UtcNow,
                    Parts =
                    [
                        new TextPart("I checked it."),
                        new ToolResultPart(callId, "call", false, JsonSerializer.SerializeToElement("outside answer")),
                    ],
                },
            ];
            await services.GetRequiredService<MessageRepository>().AppendMessages(thread, messages, RunWorld.Token);
            return true;
        });

    private static BuiltinTool Tool(EngineHost host, string name) =>
        host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == name);

    private static BuiltinToolCall Call(
        RunWorld world,
        EngineHost host,
        string arguments,
        Guid? threadId) =>
        new(
            JsonElement.Parse(arguments),
            world.BotId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { })
        {
            ThreadId = threadId,
        };

    #endregion
}
