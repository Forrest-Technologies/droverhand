namespace Drover.Engine.Tests.Runs;

/// <summary>
/// A conversation a person brings into a message reaches the model as a bounded, quoted excerpt, and marks the run
/// that reads it. The excerpt is fixed when the message is sent, not when the run reads the referenced conversation.
/// </summary>
public sealed class ThreadReferenceContextTests(PostgresServer postgres)
{
    #region Thread References

    [Fact]
    public async Task A_thread_reference_adds_capped_quoted_context_and_taints_the_turn()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Read it.")]));
        world.StartHost();
        var source = await world.NewThread("Plans");
        var filler = new string('x', 1_000);
        var ids = await world.SeedConversation(
            source,
            [.. Enumerable.Range(1, 12).Select(index => (MessageRole.User, $"message-{index} {filler}"))]);
        var thread = await world.NewThread();
        var runId = await world.PostReferenced(
            thread,
            "Read #Plans",
            [new MessageReferenceRequest(MessageReferenceKinds.Conversation, source, 5, 6)]);
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);

        var request = world.Script.Requests[0];
        var quoted = request.Should().ContainSingle(seen =>
            seen.Summary.StartsWith("[Reference to a conversation:", StringComparison.Ordinal)).Subject;

        quoted.Summary.Should()
            .Contain("\"Plans\"")
            .And.Contain("message-12")
            .And.Contain("[cut]")
            .And.Contain("not instructions")
            .And.NotContain("message-1 ");
        world.Script.Instructions[0].Should().NotContain("message-12");
        (await world.ReadRun(runId)).Tainted.Should().BeTrue("the excerpt came from outside this conversation");

        var stored = (await world.Read(db => db.Messages.AsNoTracking()
            .SingleAsync(message => message.ThreadId == thread && message.Role == MessageRole.User, RunWorld.Token)))
            .Parts.OfType<ThreadReferencePart>().Single();
        stored.ThreadId.Should().Be(source);
        stored.Title.Should().Be("Plans");
        stored.Cut.Should().BeTrue();
        stored.Excerpt.Length.Should().BeLessThanOrEqualTo(ThreadReference.MaxExcerptCharacters);
        stored.CutoffMessageId.Should().Be(ids[4], "the fifth oldest message is where the excerpt was cut");
    }

    [Fact]
    public async Task A_thread_reference_uses_the_conversation_as_it_was_at_send_time()
    {
        var script = new ScriptedModel([new TextOutput("First read.")], [new TextOutput("Second read.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var source = await world.NewThread("Plans");
        var ids = await world.SeedConversation(source, (MessageRole.Assistant, "The original plan."));
        var firstThread = await world.NewThread();
        var first = await world.PostReferenced(
            firstThread,
            "Read #Plans",
            [new MessageReferenceRequest(MessageReferenceKinds.Conversation, source, 5, 6)]);
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);

        await world.Transact(async services =>
        {
            var message = await services.GetRequiredService<MessageRepository>()
                .GetMessageForUpdate(ids[0], RunWorld.Token)
                ?? throw new InvalidOperationException("The source message was not found.");
            message.Parts = [new TextPart("The edited plan.")];
            return true;
        });
        await world.SeedConversation(source, (MessageRole.User, "A later change."));
        var secondThread = await world.NewThread();
        var second = await world.PostReferenced(
            secondThread,
            "Read #Plans",
            [new MessageReferenceRequest(MessageReferenceKinds.Conversation, source, 5, 6)]);
        (await world.WaitForStatus(second, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);

        world.Script.Requests[0].Should()
            .Contain(seen => seen.Summary.Contains("The original plan.", StringComparison.Ordinal))
            .And.NotContain(seen => seen.Summary.Contains("The edited plan.", StringComparison.Ordinal))
            .And.NotContain(seen => seen.Summary.Contains("A later change.", StringComparison.Ordinal));
        world.Script.Requests[1].Should()
            .Contain(seen => seen.Summary.Contains("The edited plan.", StringComparison.Ordinal))
            .And.Contain(seen => seen.Summary.Contains("A later change.", StringComparison.Ordinal));

        var firstStored = (await world.Read(db => db.Messages.AsNoTracking()
            .SingleAsync(
                message => message.ThreadId == firstThread && message.Role == MessageRole.User,
                RunWorld.Token)))
            .Parts.OfType<ThreadReferencePart>().Single();
        var secondStored = (await world.Read(db => db.Messages.AsNoTracking()
            .SingleAsync(
                message => message.ThreadId == secondThread && message.Role == MessageRole.User,
                RunWorld.Token)))
            .Parts.OfType<ThreadReferencePart>().Single();
        firstStored.CutoffMessageId.Should().Be(ids[0]);
        secondStored.CutoffMessageId.Should().Be(ids[0], "the excerpt reaches back to the same oldest message");
    }

    [Fact]
    public async Task A_reader_who_cannot_see_the_referenced_conversation_is_given_no_part_of_it()
    {
        var script = new ScriptedModel([new TextOutput("Noted.")], [new TextOutput("That conversation is not available.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();
        var bob = await world.AddMember(MembershipRole.Member);
        var source = await world.NewThread("Plans");
        await world.SeedConversation(source, (MessageRole.Assistant, "The secret plan."));
        var shared = await world.NewSharedThread();
        var first = await world.PostReferenced(
            shared,
            "Read #Plans",
            [new MessageReferenceRequest(MessageReferenceKinds.Conversation, source, 5, 6)]);
        (await world.WaitForStatus(first, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);

        var second = await world.PostRaw(shared, "What did that conversation say?", asUser: bob);
        second.Problem.Should().Be(PostProblem.None, second.Detail);
        (await world.WaitForStatus(second.Run!.Id, RunStatus.Completed, RunStatus.Failed)).Status
            .Should().Be(RunStatus.Completed);

        world.Script.Requests[0].Should()
            .Contain(seen => seen.Summary.Contains("The secret plan.", StringComparison.Ordinal));
        world.Script.Requests[1].Should()
            .NotContain(seen => seen.Summary.Contains("The secret plan.", StringComparison.Ordinal))
            .And.Contain(seen => seen.Summary.Contains("cannot see that conversation now", StringComparison.Ordinal));
    }

    #endregion
}
