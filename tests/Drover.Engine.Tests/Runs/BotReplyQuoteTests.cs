namespace Drover.Engine.Tests.Runs;

public sealed class BotReplyQuoteTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_bot_can_find_and_quote_an_earlier_person_message_in_its_answer()
    {
        var script = new ScriptedModel([new TextOutput("First answer.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var thread = await world.NewThread();
        await Complete(world, await world.Post(thread, "First question."));
        var source = (await world.ReadMessages(thread)).Single(message => message.Role is MessageRole.User);

        script.Then(
            [new ToolCallOutput("list", "conversation_reply_to")],
            [Choose("select", source.Id)],
            [new TextOutput("Here is the follow-up.")]);
        var run = await world.Post(thread, "Reply directly to my first message.");
        await Complete(world, run);

        var stored = (await world.ReadMessages(thread)).Single(message => message.Parts.OfType<QuotePart>().Any());
        stored.Role.Should().Be(MessageRole.Assistant);
        stored.Parts.OfType<TextPart>().Should().ContainSingle().Which.Text.Should().Be("Here is the follow-up.");
        var quote = stored.Parts.OfType<QuotePart>().Should().ContainSingle().Subject;
        quote.MessageId.Should().Be(source.Id);
        quote.AuthorUserId.Should().Be(world.UserId);
        quote.Excerpt.Should().Be("First question.");
        script.Requests[2].Should().Contain(message => message.Role == "tool"
            && message.Summary.Contains(source.Id.ToString()) && message.Summary.Contains("First question."));

        var events = await world.ReadEvents(run);
        var completion = events.Where(entry => entry.Type is RunEventTypes.MessageCompleted)
            .Select(RunWorld.Data<MessageCompleted>)
            .Last(entry => entry.Message.Id == stored.Id);
        completion.Message.Parts.Should().Equal(stored.ToResponse().Parts);
        events[^1].Type.Should().Be(RunEventTypes.RunCompleted);
    }

    [Fact]
    public async Task A_bot_cannot_quote_a_message_from_a_different_thread()
    {
        var script = new ScriptedModel([new TextOutput("An answer.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var otherThread = await world.NewThread();
        await Complete(world, await world.Post(otherThread, "Words from another conversation."));
        var other = (await world.ReadMessages(otherThread)).Single(message => message.Role is MessageRole.User);

        script.Then([Choose("select", other.Id)], [new TextOutput("I can answer here.")]);
        var thread = await world.NewThread();
        var run = await world.Post(thread, "Reply to another conversation.");
        await Complete(world, run);

        var call = (await world.ReadToolCalls(run)).Should().ContainSingle().Subject;
        call.IsError.Should().BeTrue();
        call.Result!.Value.GetRawText().Should().Contain("This message cannot be replied to.")
            .And.NotContain("Words from another conversation.");
        (await world.ReadMessages(thread)).SelectMany(message => message.Parts).OfType<QuotePart>().Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private static ToolCallOutput Choose(string call, Guid message) =>
        new(call, "conversation_reply_to", JsonSerializer.Serialize(new { message_id = message }));

    private static async Task Complete(RunWorld world, Guid runId)
    {
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
    }

    #endregion
}
