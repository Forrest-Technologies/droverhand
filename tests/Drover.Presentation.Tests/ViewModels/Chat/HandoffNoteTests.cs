namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>The handoff note in the target bot's conversation and the asking card's way back to it.</summary>
public sealed class HandoffNoteTests
{
    #region Private Fields

    private static readonly Guid lead = Guid.Parse("0196f1a0-0000-7000-8000-0000000000a1");

    private static readonly Guid helper = Guid.Parse("0196f1a0-0000-7000-8000-0000000000a2");

    #endregion

    #region The Note

    [Fact]
    public void A_handoff_note_shows_who_asked_the_task_the_answer_and_a_link()
    {
        var thread = Guid.CreateVersion7();
        var childRun = Guid.CreateVersion7();
        var message = new MessageView(
            Guid.CreateVersion7(),
            "assistant",
            [
                new PartView(
                    "handoff",
                    Handoff: new HandoffPartResponse(
                        childRun,
                        lead,
                        "Atlas",
                        helper,
                        thread,
                        "Find three sources.\nCheck their dates.",
                        "done",
                        "I found three current sources.",
                        true)),
            ],
            false,
            null);
        var names = new Handover(
            "Helper",
            new Dictionary<Guid, string> { [lead] = "Atlas", [helper] = "Helper" },
            (bot, work) => $"/work/{bot}/{work}",
            BotId: helper);

        var item = new[] { message }
            .ToChatMessages(handover: names)
            .Single().Tools.Single().Delegation!;
        var card = new DelegationCardViewModel { Item = item };
        card.ParametersSet();

        card.Title.Should().Be("Atlas asked");
        card.ClosedPreview.Should().Be(item.Task);
        card.State.Should().Be("Done");
        card.TaskTitle.Should().Be("Task");
        card.AnswerTitle.Should().Be("Answer");
        card.Answer.Should().Be("I found three current sources.");
        card.AnswerCutNote.Should().Be("The rest of the answer is in the handoff conversation.");
        card.LinkText.Should().Be("Open handoff conversation");
        card.LinkHref.Should().Be($"/work/{helper}/{thread}");
        card.PartTitles.Should().Equal("Task", "Answer");
    }

    [Fact]
    public void The_handoff_card_opens_the_target_bots_chat_at_the_note()
    {
        var childRun = Guid.CreateVersion7();
        var workThread = Guid.CreateVersion7();
        var note = Guid.CreateVersion7();
        var tool = new ToolCallView(
            Guid.CreateVersion7(),
            "delegate",
            "Hand work to a bot",
            $$"""{"bot_id":"{{helper}}","task":"Find three sources."}""",
            "write",
            "completed")
        {
            Delegation = new DelegationView(
                childRun,
                helper,
                workThread,
                RunView.Start(childRun) with { Status = "completed" })
            {
                Outcome = "completed",
                Answer = "Found them.",
                HandoffMessageId = note,
            },
        };
        var source = new MessageView(
            Guid.CreateVersion7(),
            "assistant",
            [new PartView("tool_call", ToolCallId: tool.ToolCallId, ToolName: "delegate", Arguments: tool.Arguments)],
            false,
            null)
        {
            RunPrincipalUserId = lead,
        };
        var names = new Handover(
            "Atlas",
            new Dictionary<Guid, string> { [lead] = "Atlas", [helper] = "Helper" },
            (bot, work) => $"/work/{bot}/{work}",
            BotId: lead,
            HandoffAddress: Addresses.Moment);

        var item = new[] { source }
            .ToChatMessages(
                ImmutableDictionary<Guid, ToolCallView>.Empty.Add(tool.ToolCallId, tool),
                handover: names,
                reader: new UsageReader(lead, false))
            .Single().Tools.Single().Delegation!;
        var card = new DelegationCardViewModel { Item = item };
        card.ParametersSet();

        card.ChatHref.Should().Be(Addresses.Moment(helper, note));
        card.ChatLinkText.Should().Be("Open in Helper's chat");

        var other = new[] { source }
            .ToChatMessages(
                ImmutableDictionary<Guid, ToolCallView>.Empty.Add(tool.ToolCallId, tool),
                handover: names,
                reader: new UsageReader(Guid.CreateVersion7(), true))
            .Single().Tools.Single().Delegation!;
        other.ChatHref.Should().BeNull("an admin reading the root is not given another person's private target chat");
    }

    #endregion
}
