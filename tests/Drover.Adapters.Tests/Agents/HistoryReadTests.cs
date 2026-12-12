namespace Drover.Adapters.Tests.Agents;

/// <summary>Database and ordering bounds for one model call over stored PostgreSQL conversation history.</summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class HistoryReadTests(PostgresFixture postgres) : IAsyncLifetime
{
    #region Private Fields

    private ServiceProvider services = null!; // set in InitializeAsync

    #endregion

    #region Interface Implementations

    public ValueTask InitializeAsync()
    {
        services = postgres.NewServices().BuildServiceProvider();
        return ValueTask.CompletedTask;
    }

    public ValueTask DisposeAsync() => services.DisposeAsync();

    #endregion

    #region Public Methods

    [Fact]
    public async Task One_model_call_makes_the_same_number_of_queries_however_many_tool_results_the_conversation_holds()
    {
        var two = await CountCommandsFor(200, 2);
        var forty = await CountCommandsFor(200, 40);
        var twoHundred = await CountCommandsFor(401, 200);

        two.Should().Be(16);
        forty.Should().Be(two);
        twoHundred.Should().Be(
            two,
            $"the model call used {two} SQL commands with 2 results and {twoHundred} with 200 results");
    }

    [Fact]
    public async Task Unanswered_calls_are_repaired_with_a_fixed_number_of_queries()
    {
        var two = await CountCommandsForUnanswered(2);
        var forty = await CountCommandsForUnanswered(40);
        var twoHundred = await CountCommandsForUnanswered(200);

        two.Should().Be(20);
        forty.Should().Be(two);
        twoHundred.Should().Be(
            two,
            $"the model call used {two} SQL commands with 2 unanswered calls and {twoHundred} with 200");
    }

    [Fact]
    public async Task A_bot_that_reads_from_a_summary_queries_only_messages_after_its_reach()
    {
        var counter = new CommandCounter();
        var model = new ScriptedModel([new TextOutput("Done.")]);
        var world = await AgentWorld.Create(services);
        var run = await world.NewRun("new", []);
        await world.Write(async db =>
        {
            var thread = await db.Threads.SingleAsync(
                found => found.Id == run.ThreadId, TestContext.Current.CancellationToken);
            thread.IsMain = true;
            thread.Summary = "Earlier messages.";
            thread.SummaryThroughPosition = 1;
        });
        await using var host = Host(model, counter);

        await Drain(host.Runtime.Execute(
            run,
            new ScriptedGovernor(new ScriptedTools()),
            TestContext.Current.CancellationToken));

        var reads = counter.Commands.Where(command =>
            command.Contains("FROM messages AS", StringComparison.Ordinal)
            && command.Contains("m.parts", StringComparison.Ordinal)
            && !command.Contains("m.run_id =", StringComparison.Ordinal)
            && command.Contains("m.shelved_at IS NULL", StringComparison.Ordinal)
            && command.Contains("ORDER BY m.position", StringComparison.Ordinal)
            && !command.Contains("m.position IS NULL", StringComparison.Ordinal));
        reads.Should().ContainSingle().Which.Should().Contain("m.position > @");
    }

    [Fact]
    public async Task A_late_tool_result_is_still_placed_after_its_call()
    {
        var model = new ScriptedModel([new TextOutput("Done.")]);
        var world = await AgentWorld.Create(services);
        var run = await world.NewRun("start", []);
        var callId = Guid.CreateVersion7();
        await Append(world, run, [
            MessageWith(2, MessageRole.Assistant, new ToolCallPart(callId, "c1", "lookup", JsonElement.Parse("{}"))),
            MessageWith(3, MessageRole.User, new TextPart("later")),
            MessageWith(4, MessageRole.Tool, new ToolResultPart(callId, "c1", false, JsonElement.Parse("42"))),
        ]);
        await using var host = new AgentRuntimeHost(postgres, model);

        await Drain(host.Runtime.Execute(
            run,
            new ScriptedGovernor(new ScriptedTools()),
            TestContext.Current.CancellationToken));

        model.Requests.Should().ContainSingle();
        model.Requests[0].Select(message => message.Summary).Should().Equal(
            "start",
            "call c1 lookup",
            "c1 = 42",
            "later");
    }

    [Fact]
    public async Task A_result_whose_call_lies_before_the_summarys_reach_is_left_out()
    {
        var model = new ScriptedModel([new TextOutput("Done.")]);
        var world = await AgentWorld.Create(services);
        var run = await world.NewRun("covered", []);
        var callId = Guid.CreateVersion7();
        await Append(world, run, [
            MessageWith(2, MessageRole.Assistant, new ToolCallPart(callId, "c1", "lookup", JsonElement.Parse("{}"))),
            MessageWith(3, MessageRole.Tool, new ToolResultPart(callId, "c1", false, JsonElement.Parse("42"))),
            MessageWith(4, MessageRole.User, new TextPart("new")),
        ]);
        await world.Write(async db =>
        {
            var thread = await db.Threads.SingleAsync(
                found => found.Id == run.ThreadId, TestContext.Current.CancellationToken);
            thread.IsMain = true;
            thread.Summary = "Covered through the call.";
            thread.SummaryThroughPosition = 2;
        });
        await using var host = new AgentRuntimeHost(postgres, model);

        await Drain(host.Runtime.Execute(
            run,
            new ScriptedGovernor(new ScriptedTools()),
            TestContext.Current.CancellationToken));

        model.Requests.Should().ContainSingle();
        model.Requests[0].Should().NotContain(message => message.Role == "tool");
        model.Requests[0][0].Summary.Should().StartWith("[Summary of the conversation so far]");
        model.Requests[0][^1].Summary.Should().Be("new");
    }

    #endregion

    #region Test Operations

    private async Task<int> CountCommandsFor(int messageCount, int resultCount)
    {
        var counter = new CommandCounter();
        var model = new ScriptedModel([new TextOutput("Done.")]);
        var world = await AgentWorld.Create(services);
        var run = await world.NewRun("start", []);
        await Append(world, run, History(messageCount, resultCount));
        await using var host = Host(model, counter);

        await Drain(host.Runtime.Execute(
            run,
            new ScriptedGovernor(new ScriptedTools()),
            TestContext.Current.CancellationToken));

        return counter.Count;
    }

    private async Task<int> CountCommandsForUnanswered(int callCount)
    {
        var counter = new CommandCounter();
        var model = new ScriptedModel([new TextOutput("Done.")]);
        var world = await AgentWorld.Create(services);
        var run = await world.NewRun("start", [new ToolSpec("lookup")]);
        await world.Write(db =>
        {
            for (var index = 0; index < callCount; index++)
            {
                var callId = Guid.CreateVersion7();
                var message = MessageWith(
                    index + 2,
                    MessageRole.Assistant,
                    new ToolCallPart(callId, $"c{index}", "lookup", JsonElement.Parse("{}")));
                message.ThreadId = run.ThreadId;
                message.RunId = run.RunId;
                message.AudienceUserId = run.PrincipalUserId;
                db.Messages.Add(message);
                db.ToolCalls.Add(new ToolCall
                {
                    Id = callId,
                    RunId = run.RunId,
                    ThreadId = run.ThreadId,
                    AudienceUserId = run.PrincipalUserId,
                    ToolId = run.Tools[0].ToolId,
                    ToolName = "lookup",
                    Arguments = JsonElement.Parse("{}"),
                    Status = ToolCallStatus.Completed,
                    Result = JsonElement.Parse("true"),
                    FinishedAt = DateTimeOffset.UtcNow,
                });
            }

            return Task.CompletedTask;
        });
        await using var host = Host(model, counter);

        await Drain(host.Runtime.Execute(
            run,
            new ScriptedGovernor(new ScriptedTools()),
            TestContext.Current.CancellationToken));

        model.Requests.Single().Count(message => message.Role == "tool").Should().Be(callCount);
        return counter.Count;
    }

    private AgentRuntimeHost Host(ScriptedModel model, CommandCounter counter) =>
        new(postgres, model, configure: services =>
            services.ConfigureDbContext<DroverDbContext>(options => options.AddInterceptors(counter)));

    private static List<Message> History(int messageCount, int resultCount)
    {
        List<Message> messages = [];
        var position = 2;

        for (var index = 0; index < resultCount; index++)
        {
            var id = Guid.CreateVersion7();
            messages.Add(MessageWith(
                position++,
                MessageRole.Assistant,
                new ToolCallPart(id, $"c{index}", "lookup", JsonElement.Parse("{}"))));
            messages.Add(MessageWith(
                position++,
                MessageRole.Tool,
                new ToolResultPart(id, $"c{index}", false, JsonElement.Parse("true"))));
        }

        while (messages.Count < messageCount - 1)
        {
            var role = messages.Count % 2 == 0 ? MessageRole.User : MessageRole.Assistant;
            messages.Add(MessageWith(position++, role, new TextPart($"message {position}")));
        }

        return messages;
    }

    private static Task Append(AgentWorld world, RunExecution run, IReadOnlyList<Message> messages) =>
        world.Write(db =>
        {
            foreach (var message in messages)
            {
                message.ThreadId = run.ThreadId;
                message.RunId = run.RunId;
                message.AudienceUserId = run.PrincipalUserId;
                db.Messages.Add(message);
            }

            return Task.CompletedTask;
        });

    private static Message MessageWith(int position, MessageRole role, MessagePart part) => new()
    {
        Position = position,
        Role = role,
        Parts = [part],
    };

    private static async Task Drain(IAsyncEnumerable<AgentEvent> events)
    {
        await foreach (var _ in events)
        {
        }
    }

    #endregion

    #region Nested Types

    private sealed class CommandCounter : DbCommandInterceptor
    {
        #region Private Fields

        private readonly ConcurrentQueue<string> commands = new();

        #endregion

        #region Properties

        public IReadOnlyList<string> Commands => [.. commands];

        public int Count => commands.Count;

        #endregion

        #region Overrides

        public override ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<DbDataReader> result,
            CancellationToken cancellationToken = default)
        {
            commands.Enqueue(command.CommandText);
            return base.ReaderExecutingAsync(command, eventData, result, cancellationToken);
        }

        public override ValueTask<InterceptionResult<int>> NonQueryExecutingAsync(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<int> result,
            CancellationToken cancellationToken = default)
        {
            commands.Enqueue(command.CommandText);
            return base.NonQueryExecutingAsync(command, eventData, result, cancellationToken);
        }

        public override ValueTask<InterceptionResult<object>> ScalarExecutingAsync(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<object> result,
            CancellationToken cancellationToken = default)
        {
            commands.Enqueue(command.CommandText);
            return base.ScalarExecutingAsync(command, eventData, result, cancellationToken);
        }

        #endregion
    }

    #endregion
}
