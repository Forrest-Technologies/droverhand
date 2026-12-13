namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class ConversationsTests
{
    #region Public Methods

    [Fact]
    public void The_conversation_shows_what_the_person_wrote_and_what_the_bot_said()
    {
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "What time is it")),
            Message("assistant", false, new PartView("tool_call", ToolName: "time.now", Arguments: "{}")),
            Message("tool", false, new PartView("tool_result", Result: "\"12:00\"")),
            Message("assistant", false, new PartView("reasoning", "Hidden"), new PartView("text", "Noon.")),
        ];

        var shown = timeline.ToChatMessages();

        shown.Select(message => (message.FromPerson, message.Text, message.Streaming))
            .Should().Equal((true, "What time is it", false), (false, "Noon.", false));
        shown.Select(message => message.Key).Should().Equal(timeline[0].Id.ToString(), timeline[3].Id.ToString());
    }

    [Fact]
    public void A_reply_still_arriving_is_shown_as_streaming_once_it_has_words()
    {
        var empty = Message("assistant", true);
        var arriving = Message("assistant", true, new PartView("text", "Half a sent"));

        new[] { empty }.ToChatMessages().Should().BeEmpty();
        new[] { arriving }.ToChatMessages().Single().Should().Be(new ChatMessage(arriving.Id.ToString(), false, "Half a sent", true));
    }

    [Fact]
    public void A_reply_shows_its_reasoning_while_it_arrives_and_after_it_is_stored()
    {
        var arriving = Message("assistant", true, new PartView("reasoning", "Check the sample"));
        var stored = Message("assistant", false, new PartView("reasoning", "Check the sample page."), new PartView("text", "Done."));

        var thinking = new[] { arriving }.ToChatMessages().Single();
        var finished = new[] { stored }.ToChatMessages().Single();

        thinking.Should().Match<ChatMessage>(message => message.Text == string.Empty && message.Thinking);
        thinking.Reasoning.Should().Be("Check the sample");
        finished.Reasoning.Should().Be("Check the sample page.");
        finished.Thinking.Should().BeFalse();
    }

    [Fact]
    public void Reasoning_saved_in_pieces_reads_as_one_text_and_a_tool_call_keeps_two_thoughts_apart()
    {
        var reply = Message(
            "assistant",
            false,
            new PartView("reasoning", "Let"),
            new PartView("reasoning", " me check whether the sample"),
            new PartView("reasoning", " page lists it."),
            new PartView("tool_call", ToolName: "web.search", Arguments: "{}"),
            new PartView("reasoning", "It does."),
            new PartView("reasoning", " "),
            new PartView("text", "Yes."));

        var shown = new[] { reply }.ToChatMessages().Single();

        shown.Reasoning.Should().Be("Let me check whether the sample page lists it.\n\nIt does. ");
    }

    [Fact]
    public void Words_handed_over_in_pieces_around_their_sources_read_as_one_text()
    {
        var reply = Message(
            "assistant",
            false,
            new PartView("text", "Yes"),
            new PartView("source", "Sample page", Url: "https://www.sample.example/page"),
            new PartView("text", ", the sample page lists it."),
            new PartView("text", " It was changed this week."));

        new[] { reply }.ToChatMessages().Single().Text.Should().Be("Yes, the sample page lists it. It was changed this week.");
    }

    [Fact]
    public void Explicit_paragraphs_survive_thoughts_and_tool_calls()
    {
        var reply = Message(
            "assistant",
            false,
            new PartView("text", "Checking the sample page."),
            new PartView("reasoning", "It lists it."),
            new PartView("text", "\n\n"),
            new PartView("text", "It does."),
            new PartView("tool_call", ToolName: "web.search", Arguments: "{}"),
            new PartView("text", "\n\nAnd it was changed this week."));

        new[] { reply }.ToChatMessages().Single().Text.Should().Be("Checking the sample page.\n\nIt does.\n\nAnd it was changed this week.");
    }

    [Theory]
    [InlineData("C", "licks land.", "Clicks land.")]
    [InlineData("Test", "ing now.", "Testing now.")]
    [InlineData("Only", " cards render.", "Only cards render.")]
    [InlineData("In", ". Already signed in.", "In. Already signed in.")]
    [InlineData("Page", "\n\nNext paragraph.", "Page\n\nNext paragraph.")]
    [InlineData("3.", "14", "3.14")]
    [InlineData("System.", "Text", "System.Text")]
    public void Interruptions_inside_a_streamed_sentence_preserve_the_exact_text(string start, string end, string expected)
    {
        var kinds = (string[])["reasoning", "tool_call", "tool_result"];
        foreach (var kind in kinds)
        {
            var reply = Message("assistant", false, new PartView("text", start),
                new PartView(kind, "Checking.", ToolName: "local.browser", Arguments: "{}"), new PartView("text", end));
            var replies = (MessageView[])[reply];
            replies.ToChatMessages().Single().Text.Should().Be(expected, kind);
            var spaced = Message("assistant", false, new PartView("text", "Done."),
                new PartView(kind, "Checking.", ToolName: "local.browser", Arguments: "{}"),
                new PartView("text", " "), new PartView("text", "next step"));
            replies = [spaced];
            replies.ToChatMessages().Single().Text.Should().Be("Done. next step", kind);
        }
    }

    [Fact]
    public void A_reply_shows_the_web_sources_it_cites_once_each_with_a_title()
    {
        var reply = Message(
            "assistant",
            false,
            new PartView("text", "Cited."),
            new PartView("source", "Sample page", Url: "https://www.sample.example/page"),
            new PartView("source", "Same page again", Url: "https://www.sample.example/page"),
            new PartView("source", Url: "http://sample.example/untitled"),
            new PartView("source", "Not a web address", Url: "javascript:alert(1)"));

        var sources = new[] { reply }.ToChatMessages().Single().Sources;

        sources.Should().Equal(
            new SourceLink("Sample page", "https://www.sample.example/page", "sample.example"),
            new SourceLink("sample.example", "http://sample.example/untitled", "sample.example"));
    }

    [Fact]
    public void A_reply_without_reasoning_or_sources_shows_neither()
    {
        var reply = Message("assistant", false, new PartView("text", "Plain."));

        var shown = new[] { reply }.ToChatMessages().Single();

        shown.Reasoning.Should().BeNull();
        shown.Sources.Should().BeEmpty();
        shown.Thinking.Should().BeFalse();
    }

    [Fact]
    public void A_message_the_bot_has_not_taken_yet_is_shown_as_pending()
    {
        var waiting = Message("user", false, new PartView("text", "One more thing")) with { IsPending = true };

        new[] { waiting }.ToChatMessages().Single().Pending.Should().BeTrue();
    }

    [Fact]
    public void A_message_a_schedule_sent_names_the_schedule_by_its_time_or_says_it_was_removed()
    {
        var scheduled = Message("user", false, new PartView("text", "Brief me")) with { ScheduleId = Guid.CreateVersion7(), ScheduleCron = "30 9 * * 1-5" };
        var orphaned = Message("user", false, new PartView("text", "Brief me")) with { ScheduleId = Guid.CreateVersion7() };
        var typed = Message("user", false, new PartView("text", "Hello"));

        var shown = new[] { scheduled, orphaned, typed }.ToChatMessages();

        shown.Select(message => message.SentBy).Should().Equal(
            "Sent by the routine 'Every weekday at 09:30'",
            "Sent by a routine that has since been removed",
            null);
        shown.Should().OnlyContain(message => message.FromPerson, "a schedule sends on its owner's behalf, on the person's side of the conversation");
    }

    [Fact]
    public void A_bot_is_thinking_while_it_works_and_has_said_nothing()
    {
        var working = RunView.Start(Guid.CreateVersion7()) with { Status = "running" };

        working.IsThinking().Should().BeTrue();
        (working with { Messages = [Message("assistant", true)] }).IsThinking().Should().BeTrue();
        (working with { Messages = [Message("assistant", true, new PartView("text", "Words"))] }).IsThinking().Should().BeFalse();
        (working with { Status = "completed" }).IsThinking().Should().BeFalse();
    }

    [Fact]
    public void A_bot_is_not_thinking_while_its_tool_runs_or_while_it_waits_for_a_person()
    {
        var working = RunView.Start(Guid.CreateVersion7()) with { Status = "running" };
        var call = new ToolCallView(Guid.CreateVersion7(), "sandbox.run", "Run a command", "{}", "ask", "running");

        (working with { ToolCalls = [call] }).IsThinking().Should().BeFalse();
        (working with { ToolCalls = [call with { State = "completed" }] }).IsThinking().Should().BeTrue("the tool is done and the bot goes on");
        var waiting = working with { Status = "waiting", Reason = "awaiting_approval", ToolCalls = [call with { State = "awaiting_approval" }] };
        waiting.IsThinking().Should().BeFalse();
        waiting.Notice().Should().BeNull("the waiting call's own card asks the question");
        (waiting with { Reason = "awaiting_input" }).Notice().Should().Contain("cannot ask for yet");
    }

    [Fact]
    public void A_call_shows_after_the_words_of_the_reply_that_made_it_and_a_call_not_stored_yet_after_the_runs_newest_message()
    {
        var callId = Guid.CreateVersion7();
        var later = Guid.CreateVersion7();
        var reply = Message("assistant", false, new PartView("text", "Looking."), new PartView("tool_call", ToolCallId: callId, ToolName: "time_now", Arguments: "{}"));
        var result = Message("tool", false, new PartView("tool_result", ToolCallId: callId, Result: """{"utc":"noon"}"""));
        var streaming = Message("assistant", true);
        var run = RunView.Start(Guid.CreateVersion7()) with
        {
            Status = "running",
            Messages = [reply, streaming],
            ToolCalls =
            [
                new(callId, "time.now", "Current time", "{}", "allow", "completed"),
                new(later, "sandbox.run", "Run a command", """{"command":"ls"}""", "allow", "running"),
            ],
        };

        var shown = new[] { Message("user", false, new PartView("text", "Time?")), reply, result, streaming }.ToChatMessages(run.ToolCalls.ToDictionary(tool => tool.ToolCallId), run);

        shown.Select(message => (message.Text, string.Join(",", message.Tools.Select(tool => tool.Label))))
            .Should().Equal(("Time?", ""), ("Looking.", "Checked the time"), ("", "Running a command"));
        shown[1].Tools[0].Result.Should().Contain("noon", "the stored result is shown");
        shown[2].Key.Should().Be(streaming.Id.ToString(), "the call joins the reply being written, which will make it");
    }

    [Fact]
    public void A_failed_run_is_not_a_notice_because_the_conversation_ends_with_its_failure_line()
    {
        var failed = RunView.Start(Guid.CreateVersion7()) with { Status = "failed", Error = new("unauthorized", "The provider rejected the API key.") };

        failed.Notice().Should().BeNull();
    }

    [Fact]
    public void A_stopped_run_is_a_notice_not_a_failure()
    {
        var stopped = RunView.Start(Guid.CreateVersion7()) with { Status = "cancelled" };

        stopped.Notice().Should().Be("You stopped this reply.");
        (stopped with { Status = "completed" }).Notice().Should().BeNull();
    }

    #endregion

    #region Files

    [Fact]
    public void A_messages_files_are_shown_at_the_address_given_and_a_message_with_only_files_is_kept()
    {
        var file = new FileResponse(Guid.NewGuid(), "cat.png", "image/png", FileKinds.Image, 2048, 64, 48);
        var withFile = new MessageView(Guid.NewGuid(), "user", [new PartView("image", File: file)], false, null);

        var shown = new[] { withFile }.ToChatMessages(fileAddress: id => $"/files/{id}").Single();
        var without = new[] { withFile }.ToChatMessages();

        shown.Text.Should().BeEmpty();
        shown.Files.Should().ContainSingle().Which.Should().BeEquivalentTo(
            new { file.Id, Name = "cat.png", Href = $"/files/{file.Id}", FromBot = false, Width = 64, Height = 48 });
        without.Should().BeEmpty("without an address there is nothing to show");
    }

    #endregion

    #region What a Reply Used

    [Fact]
    public void What_a_reply_used_is_offered_once_at_the_last_words_of_each_finished_run_and_not_while_it_works()
    {
        var first = Guid.CreateVersion7();
        var second = Guid.CreateVersion7();
        MessageView[] stored =
        [
            Message("user", false, new PartView("text", "Plan it")),
            Message("assistant", false, new PartView("text", "Thinking aloud.")) with { RunId = first },
            Message("assistant", false, new PartView("text", "Here is the plan.")) with { RunId = first },
            Message("user", false, new PartView("text", "And now?")),
        ];
        var arriving = Message("assistant", true, new PartView("text", "Working on"));
        var working = RunView.Start(second) with { Status = "running", Messages = [arriving] };

        var reader = new UsageReader(Guid.CreateVersion7(), IsSpaceAdmin: true);
        var whileWorking = stored.Append(arriving).ToChatMessages(run: working, reader: reader);
        var done = stored.Append(arriving with { IsStreaming = false }).ToChatMessages(run: working with { Status = "completed" }, reader: reader);

        whileWorking.Select(message => (message.Text, message.RunId, message.EndsReply)).Should().Equal(
            ("Plan it", null, false),
            ("Thinking aloud.", first, false),
            ("Here is the plan.", first, true),
            ("And now?", null, false),
            ("Working on", second, false));
        done[^1].Should().Match<ChatMessage>(message => message.RunId == second && message.EndsReply);
    }

    [Fact]
    public void In_a_shared_conversation_a_member_is_offered_what_their_own_replies_used_and_an_admin_every_reply()
    {
        var alice = Guid.CreateVersion7();
        var bob = Guid.CreateVersion7();
        var aliceRun = Guid.CreateVersion7();
        var bobRun = Guid.CreateVersion7();
        MessageView[] shared =
        [
            Message("user", false, new PartView("text", "Alice asks")),
            Message("assistant", false, new PartView("text", "Answer for Alice.")) with { RunId = aliceRun, RunPrincipalUserId = alice },
            Message("user", false, new PartView("text", "Bob asks")),
            Message("assistant", false, new PartView("text", "Answer for Bob.")) with { RunId = bobRun, RunPrincipalUserId = bob },
        ];

        static IEnumerable<string> Offered(IReadOnlyList<ChatMessage> shown) => shown.Where(message => message.EndsReply).Select(message => message.Text);

        Offered(shared.ToChatMessages(reader: new UsageReader(bob, IsSpaceAdmin: false))).Should().Equal(
            ["Answer for Bob."], "the server answers a member only for the runs that act for them");
        Offered(shared.ToChatMessages(reader: new UsageReader(alice, IsSpaceAdmin: false))).Should().Equal("Answer for Alice.");
        Offered(shared.ToChatMessages(reader: new UsageReader(Guid.CreateVersion7(), IsSpaceAdmin: true))).Should().Equal("Answer for Alice.", "Answer for Bob.");
        Offered(shared.ToChatMessages()).Should().BeEmpty("without a reader nothing is offered");
    }

    [Fact]
    public void ConversationStatus_shows_tokens_for_finished_reply_without_text_and_when_cost_is_unknown()
    {
        var run = Guid.CreateVersion7();
        var user = Guid.CreateVersion7();
        var call = Guid.CreateVersion7();
        var reply = Message(
            "assistant",
            false,
            new PartView("tool_call", ToolCallId: call, ToolName: "conversation.show", Arguments: "{}")) with
        {
            RunId = run,
            RunPrincipalUserId = user,
        };

        var shown = new[] { reply }.ToChatMessages(reader: new UsageReader(user, IsSpaceAdmin: false)).Single();

        shown.Text.Should().BeEmpty();
        shown.Tools.Should().ContainSingle();
        shown.RunId.Should().Be(run);
        shown.FinishesReply.Should().BeTrue();
        shown.EndsReply.Should().BeTrue();
    }

    [Fact]
    public void A_messages_versions_are_switched_at_the_message_and_a_replys_at_its_last_words()
    {
        var earlier = Guid.CreateVersion7();
        var otherReply = Guid.CreateVersion7();
        var asked = Message("user", false, new PartView("text", "Sample question, edited."));
        var callId = Guid.CreateVersion7();
        var called = Message("assistant", false, new PartView("tool_call", ToolCallId: callId, ToolName: "sample.look", Arguments: "{}"));
        var answered = Message("assistant", false, new PartView("text", "Sample answer."));
        MessageView[] timeline =
        [
            asked with { Versions = [earlier, asked.Id] },
            called with { Versions = [otherReply, called.Id, Guid.CreateVersion7()] },
            Message("tool", false, new PartView("tool_result", ToolCallId: callId, Result: "{}")),
            answered,
        ];

        var shown = timeline.ToChatMessages();

        shown[0].Versions.Should().Be(new VersionSwitch(2, 2, earlier, null));
        shown.Single(message => message.Key == answered.Id.ToString()).Versions.Should().Be(
            new VersionSwitch(2, 3, otherReply, timeline[1].Versions![2]),
            "the reply's versions are switched where it ends, at its words");
        shown.Single(message => message.Key == called.Id.ToString()).Versions.Should().BeNull();
    }

    [Fact]
    public void Only_the_last_message_offers_an_edit_and_only_its_reply_offers_another_while_nothing_works()
    {
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "First")),
            Message("assistant", false, new PartView("text", "First answer.")),
            Message("user", false, new PartView("text", "Second")),
            Message("assistant", false, new PartView("text", "Second answer.")) with { Versions = [Guid.CreateVersion7(), Guid.CreateVersion7()] },
        ];
        timeline[3] = timeline[3] with { Versions = [Guid.CreateVersion7(), timeline[3].Id] };

        var idle = timeline.ToChatMessages().OfferingVersions(idle: true);
        var working = timeline.ToChatMessages().OfferingVersions(idle: false);
        var pending = timeline.Append(Message("user", false, new PartView("text", "Third")) with { IsPending = true }).ToChatMessages().OfferingVersions(idle: true);

        idle.Select(message => (message.MayEdit, message.MayRegenerate)).Should().Equal((false, false), (false, false), (true, false), (false, true));
        idle[3].Versions!.Enabled.Should().BeTrue();
        working.Should().OnlyContain(message => !message.MayEdit && !message.MayRegenerate);
        working[3].Versions!.Enabled.Should().BeFalse("the server does not switch versions while the bot works");
        pending.Should().OnlyContain(message => !message.MayEdit && !message.MayRegenerate, "a message waits to be answered");
    }

    [Fact]
    public void A_conversation_that_ends_with_the_persons_message_offers_its_edit_and_no_other_reply()
    {
        MessageView[] timeline = [Message("user", false, new PartView("text", "Unanswered"))];

        var shown = timeline.ToChatMessages().OfferingVersions(idle: true);

        shown.Single().Should().Match<ChatMessage>(message => message.MayEdit && !message.MayRegenerate);
    }

    #endregion

    #region Message actions

    [Fact]
    public void Every_message_of_the_person_may_be_edited_and_sent_again_and_every_reply_written_again_while_the_conversation_is_free()
    {
        var mine = Guid.NewGuid();
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "First")) with { AuthorUserId = mine },
            Message("assistant", false, new PartView("text", "First answer.")) with { RunId = Guid.NewGuid(), RunPrincipalUserId = mine },
            Message("user", false, new PartView("text", "Second")) with { AuthorUserId = mine },
            Message("assistant", false, new PartView("text", "Second answer.")) with { RunId = Guid.NewGuid(), RunPrincipalUserId = mine },
        ];
        var reader = new UsageReader(mine, false);

        var free = timeline.ToChatMessages(reader: reader).OfferingVersions(idle: true);
        var busy = timeline.ToChatMessages(reader: reader).OfferingVersions(idle: false);

        free.Select(message => (message.MayResend, message.MayAnother)).Should().Equal((true, false), (false, true), (true, false), (false, true));
        free.Should().OnlyContain(message => message.MayDelete);
        free.Where(message => !message.FromPerson).Should().OnlyContain(message => message.MayChangeText);
        free.Where(message => message.FromPerson).Should().OnlyContain(message => !message.MayChangeText, "a sent message is edited and sent again");
        busy.Should().OnlyContain(message => !message.MayResend && !message.MayAnother && !message.MayDelete && !message.MayChangeText);
    }

    [Fact]
    public void Another_members_message_and_the_reply_written_for_them_can_only_be_copied()
    {
        var mine = Guid.NewGuid();
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "Theirs")) with { AuthorUserId = Guid.NewGuid() },
            Message("assistant", false, new PartView("text", "For them.")) with { RunId = Guid.NewGuid(), RunPrincipalUserId = Guid.NewGuid() },
        ];

        var shown = timeline.ToChatMessages(reader: new UsageReader(mine, false)).OfferingVersions(idle: true);

        shown.Select(message => ChatRows.MessageActions(message, true, true, true, true))
            .Should().OnlyContain(actions => actions.SequenceEqual(new[] { MessageAction.Copy }));
    }

    [Fact]
    public void A_message_waiting_to_be_sent_may_be_unsent_or_rewritten_while_the_bot_works_and_nothing_else_may()
    {
        var mine = Guid.NewGuid();
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "Waiting")) with { IsPending = true, AuthorUserId = mine },
        ];

        var shown = timeline.ToChatMessages(reader: new UsageReader(mine, false)).OfferingVersions(idle: false).Single();

        ChatRows.MessageActions(shown, true, true, true, true).Should().Equal(MessageAction.Copy, MessageAction.EditText, MessageAction.Delete);
    }

    [Fact]
    public void A_reply_still_arriving_offers_copy_and_nothing_else_and_a_menu_never_lists_what_it_cannot_do()
    {
        var arriving = new ChatMessage(Guid.NewGuid().ToString(), false, "Half an answ", Streaming: true) with { MayDelete = true, MayChangeText = true };
        var finished = new ChatMessage(Guid.NewGuid().ToString(), false, "An answer.") with { MayDelete = true, MayChangeText = true, MayAnother = true };

        ChatRows.MessageActions(arriving, true, true, true, true).Should().Equal(MessageAction.Copy);
        ChatRows.MessageActions(finished, true, true, true, true).Should().Equal(MessageAction.Copy, MessageAction.EditText, MessageAction.AnotherReply, MessageAction.Delete);
        ChatRows.MessageActions(finished, false, false, false, false).Should().Equal([MessageAction.Copy], "the screen has no way to ask the server");
    }

    [Fact]
    public void Only_the_last_words_of_a_reply_are_rewritten_in_place_and_every_message_has_its_menu_button()
    {
        var mine = Guid.NewGuid();
        var run = Guid.NewGuid();
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "Ask")) with { AuthorUserId = mine },
            Message("assistant", false, new PartView("text", "Working on it.")) with { RunId = run, RunPrincipalUserId = mine },
            Message("assistant", false, new PartView("text", "Done.")) with { RunId = run, RunPrincipalUserId = mine },
        ];

        var shown = timeline.ToChatMessages(reader: new UsageReader(mine, false)).OfferingVersions(idle: true);

        shown.Select(message => message.MayChangeText).Should().Equal(false, false, true);
        shown.Select(message => ChatRows.ShowsMoreButton(message, ChatRows.MessageActions(message, true, true, true, true, canFork: true)))
            .Should().Equal([true, true, true], "every message carries the way to its own menu, not only the last");
        ChatRows.ShowsMoreButton(shown[0] with { Pending = true }, [MessageAction.Copy]).Should().BeFalse("a menu that would only copy adds nothing beside the copy button");
    }

    [Fact]
    public void Every_settled_message_can_be_forked_at_and_a_reply_still_arriving_cannot()
    {
        var mine = Guid.NewGuid();
        MessageView[] timeline =
        [
            Message("user", false, new PartView("text", "Ask")) with { AuthorUserId = mine },
            Message("assistant", false, new PartView("text", "Answer")) with { RunId = Guid.NewGuid(), RunPrincipalUserId = mine },
            Message("user", false, new PartView("text", "Ask again")) with { AuthorUserId = mine },
            Message("assistant", false, new PartView("text", "Answering")) with { RunId = Guid.NewGuid(), RunPrincipalUserId = mine },
        ];
        var settled = timeline.ToChatMessages(reader: new UsageReader(mine, false));

        var quiet = settled.OfferingVersions(idle: true);
        var working = settled.OfferingVersions(idle: false);

        quiet.Select(message => message.MayFork).Should().Equal(true, true, true, true);
        working.Select(message => message.MayFork).Should().Equal([true, true, true, false], "the reply being written is not there to fork yet");
        quiet.Select(message => ChatRows.MessageActions(message, true, true, true, true, canFork: true).Contains(MessageAction.Fork))
            .Should().Equal(true, true, true, true);
        ChatRows.MessageActions(quiet[1], true, true, true, true).Should().NotContain(MessageAction.Fork, "a screen with no way to fork offers none");
    }

    #endregion

    #region Private Methods

    private static MessageView Message(string role, bool streaming, params PartView[] parts) =>
        new(Guid.CreateVersion7(), role, [.. parts], streaming, null);

    #endregion
}
