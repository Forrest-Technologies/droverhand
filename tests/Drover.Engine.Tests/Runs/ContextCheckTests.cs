namespace Drover.Engine.Tests.Runs;

public sealed class ContextCheckTests(PostgresServer postgres)
{
    #region Public Methods

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task Repeated_reads_preserve_history_and_reuse_an_observed_provider_cache(bool cached)
    {
        var payload = new string('x', 4000);
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read, JsonSerializer.Serialize(new { payload }));
        var script = new ScriptedModel(
            [new ToolCallOutput("first", "test_lookup")],
            [new ToolCallOutput("second", "test_lookup")],
            [new ToolCallOutput("third", "test_lookup")],
            [new TextOutput("No change.")],
            [new ToolCallOutput("fourth", "test_lookup")],
            [new TextOutput("Still unchanged.")]);
        await using var world = await RunWorld.Create(postgres, script, tools);
        world.Model.BeforeCall = index =>
        {
            world.Model.UsagePerCall = new ModelTokenUsage(10, 5, 15)
            {
                CachedInputTokens = cached && index is 0 or 4 ? 5 : 0,
            };
            return Task.CompletedTask;
        };
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.MemorySettings = new MemorySettings { KeepRecentMessages = 1 };
            return true;
        });
        world.StartHost();
        var thread = await world.NewThread();
        var run = await world.WaitForStatus(await world.Post(thread, "Check three times."), RunStatus.Completed);

        tools.Count("test.lookup").Should().Be(3);
        var stored = (await world.ReadMessages(thread)).SelectMany(message => message.Parts).OfType<ToolResultPart>();
        stored.Select(part => part.Result.GetProperty("payload").GetString()).Should().Equal(payload, payload, payload);
        var requests = world.Model.Requests;
        requests.Should().HaveCount(4);
        var results = requests[^1].Messages.SelectMany(message => message.Contents).OfType<ModelToolResult>().ToList();
        results.Select(result => result.CallId).Should().Equal("first", "second", "third");
        if (cached)
        {
            string[] previous = [];
            foreach (var request in requests)
            {
                var current = request.Messages.SelectMany(message => message.Contents)
                    .OfType<ModelToolResult>().Select(result => result.Result.GetRawText()).ToArray();
                current.Take(previous.Length).Should().Equal(previous);
                previous = current;
            }

            results.Should().OnlyContain(result => result.Result.ValueKind == JsonValueKind.Object);
        }
        else
        {
            results.Take(2).Should().OnlyContain(result => result.Result.ValueKind == JsonValueKind.String);
        }

        results[^1].Result.GetProperty("payload").GetString().Should().Be(payload);
        var steps = (await world.ReadEvents(run.Id)).Where(item => item.Type == RunEventTypes.StepStarted)
            .Select(RunWorld.Data<StepChanged>);
        steps.Select(step => step.Shortened).Should().Equal(false, false, !cached, !cached);

        if (cached)
        {
            await world.WaitForStatus(await world.Post(thread, "Check once more."), RunStatus.Completed);
            var followUp = world.Model.Requests.Skip(4).ToList();
            followUp.Should().HaveCount(2);

            // The earlier run's long results are given cut to their opening, the same way on every call of the later
            // run, so that run still reuses its own cache.
            var earlier = followUp.Select(request => request.Messages.SelectMany(message => message.Contents)
                .OfType<ModelToolResult>().Take(3).Select(item => item.Result.GetRawText()).ToList()).ToList();
            earlier[0].Should().HaveCount(3).And.OnlyContain(text => text.Contains("This result is from an earlier turn", StringComparison.Ordinal));
            earlier[1].Should().Equal(earlier[0]);
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task An_unknown_context_gets_one_shorter_retry_after_the_provider_refuses_it(bool refusesAgain)
    {
        var longAnswer = new string('x', 8000);
        var script = new ScriptedModel([new TextOutput(longAnswer)], [new TextOutput("Finished.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.MemorySettings = new MemorySettings { KeepRecentMessages = 1 };
            return true;
        });
        world.StartHost();
        var thread = await world.NewThread();
        await world.WaitForStatus(await world.Post(thread, "First"), RunStatus.Completed);
        world.Model.BeforeCall = call =>
        {
            if (call == 1 || refusesAgain && call == 2)
            {
                world.Model.FailNext = new ModelProviderException(ModelFailure.TooLong, "Too long.");
            }

            return Task.CompletedTask;
        };

        var run = await world.WaitForStatus(await world.Post(thread, "Continue"), RunStatus.Completed, RunStatus.Failed);
        world.Model.Requests.Should().HaveCount(3);
        TokenEstimate.Request(world.Model.Requests[2]).Should().BeLessThan(TokenEstimate.Request(world.Model.Requests[1]));
        run.Status.Should().Be(refusesAgain ? RunStatus.Failed : RunStatus.Completed);
        if (refusesAgain)
        {
            run.Error!.Code.Should().Be("context_too_long");
        }

        (await world.ReadMessages(thread)).SelectMany(message => message.Parts).OfType<TextPart>().Should().Contain(part => part.Text == longAnswer);
    }

    [Fact]
    public async Task A_single_oversized_message_is_refused_before_the_provider_is_called()
    {
        var script = new ScriptedModel([new TextOutput("Unexpected.")]);
        await using var world = await RunWorld.Create(postgres, script);
        await world.Read(async db =>
        {
            var entry = await db.ModelCatalog.SingleAsync(RunWorld.Token);
            entry.Capabilities = new ModelCapabilities { ContextTokens = 2048 };
            return true;
        });
        world.StartHost();
        var run = await world.WaitForStatus(await world.Post(await world.NewThread(), new string('x', 10000)), RunStatus.Completed, RunStatus.Failed);
        run.Error!.Code.Should().Be("context_too_long");
        world.Model.Requests.Should().BeEmpty();
    }

    #endregion
}
