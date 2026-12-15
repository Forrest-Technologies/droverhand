namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// The quiet line of actions under a finished reply: which replies offer to copy their words, the usage of the reply,
/// another reply and their versions, in what order, and which replies keep them out of sight until asked.
/// </summary>
public sealed class ReplyFooterTests
{
    #region Usage

    [Fact]
    public void Inline_metrics_use_the_same_totals_and_never_invent_a_price()
    {
        var detail = new RunUsageDetail(Guid.CreateVersion7(), "USD", new UsageFigure(null, 10, 5), null);
        ReplyUsageViewModel.Metrics(detail).Should().Be("In\u00a010\u2003Out\u00a05");
        var team = new RunUsageDetail(detail.RunId, "USD", detail.Own, new UsageFigure(0.02m, 1_040, 200));
        ReplyUsageViewModel.Metrics(team).Should().Be("In\u00a01,040\u2003Out\u00a0200\u2003$0.02");
    }

    [Fact]
    public void Speed_and_price_stay_with_their_units_and_partial_costs_stay_in_details()
    {
        var detail = new RunUsageDetail(Guid.CreateVersion7(), "EUR", new(0.0012m, 12_345, 200), null)
        {
            OutputTokensPerSecond = 42.47,
        };
        ReplyUsageViewModel.Metrics(detail).Should().EndWith("42.5\u00a0tok/s\u2003EUR\u00a00.0012");
        ReplyUsageViewModel.MetricsName(detail).Should().Contain("42.5 output tokens per second");
        var partial = detail with { Tree = new(0.04m, 13_000, 250, true) };
        ReplyUsageViewModel.Metrics(partial).Should().EndWith("42.5\u00a0tok/s");
        ReplyUsageViewModel.MetricsName(partial).Should().NotContain("cost");
        ReplyUsageViewModel.Metrics(detail with { OutputTokensPerSecond = 0 }).Should().NotContain("tok/s");
        ReplyUsageViewModel.Metrics(detail with { Own = new(0.00001m, 10, 2) }).Should().Contain("<EUR\u00a00.0001");
    }

    [Fact]
    public async Task Inline_metrics_and_the_detail_action_share_a_pending_read()
    {
        var reads = 0;
        var waiting = new TaskCompletionSource<RunUsageDetail>();
        var id = Guid.CreateVersion7();
        var usage = new ReplyUsageViewModel(id, _ =>
        {
            reads++;
            return waiting.Task;
        }, NullLogger.Instance);
        var inline = usage.Read();
        var opening = usage.Toggle();
        waiting.SetResult(new RunUsageDetail(id, "USD", new UsageFigure(0.004m, 10, 5), null));
        await Task.WhenAll(inline, opening);
        reads.Should().Be(1);
        ReplyUsageViewModel.Metrics(usage.Detail!).Should().Contain("$0.004");
    }

    [Fact]
    public async Task A_replys_usage_is_read_when_asked_for_and_titled_as_its_action_is_named()
    {
        var detail = new RunUsageDetail(Guid.CreateVersion7(), "USD", new UsageFigure(0.02m, 1_000, 200), null);
        var asked = 0;
        var usage = new ReplyUsageViewModel(detail.RunId, _ => Task.FromResult(Count(detail)), NullLogger.Instance, "vendor/sample-stronger");

        ReplyUsageViewModel.Label.Should().Be("Usage for this reply");
        ReplyUsageViewModel.Adding.Should().Be("Loading usage.");
        usage.WrittenBy.Should().Be("Model: vendor/sample-stronger");
        asked.Should().Be(0, "nothing is read until a person asks");

        await usage.Toggle();

        usage.Lines.Should().NotBeEmpty();
        asked.Should().Be(1);

        usage.Model = "vendor/another";
        usage.WrittenBy.Should().Be("Model: vendor/another", "the model can become known after the view model was made");
        usage.Detail.Should().BeSameAs(detail, "what was read stays");

        RunUsageDetail Count(RunUsageDetail read)
        {
            asked++;
            return read;
        }
    }

    [Fact]
    public async Task Usage_that_could_not_be_read_says_so_in_the_words_of_the_design()
    {
        var usage = new ReplyUsageViewModel(
            Guid.CreateVersion7(),
            _ => Task.FromException<RunUsageDetail>(new HttpRequestException("unreachable")),
            NullLogger.Instance);

        await usage.Toggle();

        usage.Problem.Should().StartWith("DroverHand could not load usage. ");
        usage.Lines.Should().BeEmpty();
    }

    [Fact]
    public void Every_reply_whose_usage_may_be_read_offers_it_the_newest_too()
    {
        var reply = new ChatMessage("a", false, "Here is the plan.") { RunId = Guid.CreateVersion7(), FinishesReply = true, EndsReply = true };

        ChatRows.FooterParts(reply, canRegenerate: false, canSwitch: false, canReadUsage: true)
            .Should().Equal(FooterPart.Usage);
        ChatRows.FooterParts(reply, canRegenerate: false, canSwitch: false, canReadUsage: false)
            .Should().BeEmpty("the reply copies from beside its words, so a line holding only a second copy is not drawn");
    }

    #endregion

    #region Regenerate

    [Fact]
    public void Another_reply_is_offered_only_where_the_reply_may_be_written_again()
    {
        var reply = new ChatMessage("a", false, "Here is the plan.") { EndsReply = true, MayRegenerate = true };

        ChatRows.OffersRegenerate(reply, canAsk: true).Should().BeTrue();
        ChatRows.OffersRegenerate(reply with { MayRegenerate = false }, canAsk: true).Should().BeFalse();
        ChatRows.OffersRegenerate(reply, canAsk: false).Should().BeFalse("a screen without a way to ask offers nothing");
        ChatRows.OffersRegenerate(reply with { Streaming = true }, canAsk: true).Should().BeFalse("nothing stands under words still arriving");
        ChatRows.OffersRegenerate(new ChatMessage("b", true, "Hello") { MayRegenerate = true }, canAsk: true).Should().BeFalse();
    }

    #endregion

    #region Order

    [Fact]
    public void The_footer_stands_copy_then_read_aloud_then_the_usage_then_another_reply_then_the_versions()
    {
        var reply = new ChatMessage(Guid.CreateVersion7().ToString(), false, "Here is the plan.")
        {
            RunId = Guid.CreateVersion7(),
            FinishesReply = true,
            EndsReply = true,
            MayRegenerate = true,
            Versions = new VersionSwitch(2, 3, Guid.CreateVersion7(), null),
        };

        ChatRows.FooterParts(reply, canRegenerate: true, canSwitch: true, canReadUsage: true)
            .Should().Equal(FooterPart.ReadAloud, FooterPart.Usage, FooterPart.Regenerate, FooterPart.Versions);
        Enum.GetValues<FooterPart>().Should().Equal(
            [FooterPart.Copy, FooterPart.ReadAloud, FooterPart.Usage, FooterPart.Regenerate, FooterPart.Versions],
            "the line places its parts in this order");
    }

    [Fact]
    public void Read_aloud_is_offered_where_copy_is_once_the_server_has_stored_the_reply()
    {
        var stored = new ChatMessage(Guid.CreateVersion7().ToString(), false, "Here is the plan.") { FinishesReply = true };

        ChatRows.OffersReadAloud(stored).Should().BeTrue();
        ChatRows.StoredId(stored).Should().Be(Guid.Parse(stored.Key));
        ChatRows.OffersReadAloud(stored with { Key = "a" }).Should().BeFalse("the server reads a message by its id");
        ChatRows.OffersReadAloud(stored with { Streaming = true }).Should().BeFalse("nothing stands under words still arriving");
        ChatRows.OffersReadAloud(stored with { UnusableToolRequest = true }).Should().BeFalse("there are no words of a reply to read");
        ChatRows.OffersReadAloud(new ChatMessage(stored.Key, true, "Hello")).Should().BeFalse();
    }

    [Fact]
    public void The_footer_holds_only_what_the_reply_and_the_screen_offer()
    {
        var reply = new ChatMessage("a", false, "Here is the plan.") { RunId = Guid.CreateVersion7(), FinishesReply = true };

        ChatRows.FooterParts(reply, canRegenerate: true, canSwitch: true, canReadUsage: true).Should().BeEmpty();
        ChatRows.FooterParts(reply with { Streaming = true }, canRegenerate: true, canSwitch: true, canReadUsage: true).Should().BeEmpty();
    }

    #endregion

    #region The Newest Reply

    [Fact]
    public void The_newest_reply_is_the_bots_last_messages_back_to_what_a_person_said()
    {
        ChatMessage[] conversation =
        [
            new("q1", true, "First"),
            new("a1", false, "An older answer."),
            new("q2", true, "Second"),
            new("a2", false, "The answer begins."),
            new("a3", false, "And goes on.") { ContinuesTurn = true },
        ];

        ChatRows.NewestReply(conversation).Should().BeEquivalentTo(["a2", "a3"]);
        ChatRows.NewestReply([]).Should().BeEmpty();
        ChatRows.NewestReply([new("q1", true, "First")]).Should().BeEmpty("nothing has been answered yet");
    }

    [Fact]
    public void A_message_sent_after_it_does_not_make_the_newest_reply_an_older_one()
    {
        ChatMessage[] conversation =
        [
            new("q1", true, "First"),
            new("a1", false, "The answer."),
            new("q2", true, "Second, not answered yet"),
        ];

        ChatRows.NewestReply(conversation).Should().BeEquivalentTo(["a1"]);
    }

    [Fact]
    public void The_list_says_which_messages_are_of_the_newest_reply_and_follows_what_it_holds()
    {
        var older = new ChatMessage("a1", false, "An older answer.");
        var newest = new ChatMessage("a2", false, "The newest answer.");
        var list = new MessageListViewModel { Messages = [new("q1", true, "First"), older, new("q2", true, "Second"), newest] };

        list.IsNewestReply(newest).Should().BeTrue();
        list.IsNewestReply(older).Should().BeFalse();

        var later = new ChatMessage("a3", false, "A later answer.");
        list.Messages = [.. list.Messages, new("q3", true, "Third"), later];

        list.IsNewestReply(later).Should().BeTrue();
        list.IsNewestReply(newest).Should().BeFalse("a reply that came after it made it an older one");
    }

    [Fact]
    public void The_newest_reply_shows_its_actions_and_an_older_one_only_while_asked()
    {
        ChatRows.ShowsActions(newest: true, revealed: false).Should().BeTrue();
        ChatRows.ShowsActions(newest: false, revealed: false).Should().BeFalse("nothing stands under an older reply at rest");
        ChatRows.ShowsActions(newest: false, revealed: true).Should().BeTrue();
    }

    [Fact]
    public void Only_an_older_finished_reply_with_something_to_offer_is_a_stop_that_reveals_its_actions()
    {
        var reply = new ChatMessage("a", false, "Here is the plan.") { FinishesReply = true };

        ChatRows.RevealsActions(reply, newest: false, hasFooter: true, leadsToRun: false).Should().BeTrue();
        ChatRows.RevealsActions(reply, newest: false, hasFooter: false, leadsToRun: true).Should().BeTrue("the way to what happened is an action too");
        ChatRows.RevealsActions(reply, newest: true, hasFooter: true, leadsToRun: true).Should().BeFalse("the newest reply's actions are already in view");
        ChatRows.RevealsActions(reply, newest: false, hasFooter: false, leadsToRun: false).Should().BeFalse("a message with nothing to offer is no stop");
        ChatRows.RevealsActions(reply with { Streaming = true }, newest: false, hasFooter: true, leadsToRun: false).Should().BeFalse();
        ChatRows.RevealsActions(new ChatMessage("b", true, "Hello"), newest: false, hasFooter: true, leadsToRun: false)
            .Should().BeFalse("a person's message is not made a stop");
    }

    #endregion

    #region Copy

    [Fact]
    public void Visible_message_copy_and_selection_controls_name_the_text_they_act_on()
    {
        var person = new ChatMessage("a", true, "Hello");
        var reply = new ChatMessage("b", false, "Hello back");

        ChatRows.CopyButtonLabel(person).Should().Be("Copy message");
        ChatRows.CopyButtonLabel(reply).Should().Be("Copy reply");
        ChatRows.SelectionFieldName(person, "Sample bot").Should().Be("Your message text");
        ChatRows.SelectionFieldName(reply, "Sample bot").Should().Be("Sample bot's reply text");
        ChatRows.SelectTextLabel.Should().Be("Select text");
    }

    [Fact]
    public void A_finished_reply_written_for_another_member_still_offers_copy_but_not_what_it_used()
    {
        var mine = Guid.CreateVersion7();
        var theirs = Guid.CreateVersion7();
        var asked = new MessageView(Guid.CreateVersion7(), "user", [new PartView("text", Text: "Plan the week")], false, null);
        var answered = new MessageView(Guid.CreateVersion7(), "assistant", [new PartView("text", Text: "Here is the plan.")], false, null)
        {
            RunId = Guid.CreateVersion7(),
            RunPrincipalUserId = theirs,
        };

        MessageView[] conversation = [asked, answered];

        var shown = conversation.ToChatMessages(reader: new UsageReader(mine, IsSpaceAdmin: false));

        var reply = shown.Single(message => !message.FromPerson);
        reply.FinishesReply.Should().BeTrue();
        reply.EndsReply.Should().BeFalse("what another member's reply used is theirs to read");
        ChatRows.OffersCopy(reply).Should().BeTrue("copy stands under every finished reply");
        ChatRows.FooterParts(reply, canRegenerate: false, canSwitch: false, canReadUsage: true)
            .Should().Equal(FooterPart.ReadAloud);
    }

    [Fact]
    public void A_finished_reply_offers_copy_even_where_no_one_reads_what_replies_used()
    {
        var answered = new MessageView(Guid.CreateVersion7(), "assistant", [new PartView("text", Text: "Done.")], false, null) { RunId = Guid.CreateVersion7() };

        MessageView[] conversation = [answered];

        var reply = conversation.ToChatMessages().Single();

        reply.FinishesReply.Should().BeTrue();
        ChatRows.OffersCopy(reply).Should().BeTrue();
    }

    [Fact]
    public void Only_a_finished_reply_where_the_footer_stands_offers_to_copy_its_words()
    {
        var ended = new ChatMessage("a", false, "Here is the plan.") { EndsReply = true };

        ChatRows.OffersCopy(ended).Should().BeTrue();
        ChatRows.OffersCopy(ended with { Streaming = true }).Should().BeFalse("words still arriving are not offered");
        ChatRows.OffersCopy(ended with { EndsReply = false }).Should().BeFalse("words between steps of a run have no footer");
        ChatRows.OffersCopy(ended with { EndsReply = false, FinishesReply = true }).Should().BeTrue("a reply finished for someone else is still copied");
        ChatRows.OffersCopy(ended with { EndsReply = false, MayRegenerate = true }).Should().BeTrue();
        ChatRows.OffersCopy(ended with { Text = string.Empty }).Should().BeFalse();
        ChatRows.OffersCopy(new ChatMessage("b", true, "Hello") { EndsReply = true }).Should().BeFalse("a person's message is not a reply");
    }

    #endregion
}
