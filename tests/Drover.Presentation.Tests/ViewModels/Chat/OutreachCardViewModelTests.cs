namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// The quiet row under a message a bot wrote on its own, against a stand-in server: the label, the two feedback chips,
/// the two that put an open loop down, and what each press leaves behind. Every name and text is a sample.
/// </summary>
public sealed class OutreachCardViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000019");

    private static readonly Guid threadId = Guid.Parse("0196f1a0-0000-7000-8000-000000000020");

    private static readonly Guid messageId = Guid.Parse("0196f1a0-0000-7000-8000-000000000021");

    private static readonly Guid draftThread = Guid.Parse("0196f1a0-0000-7000-8000-000000000022");

    private static readonly string feedback = $"/api/spaces/{SpaceId}/threads/{threadId}/messages/{messageId}/outreach/feedback";

    private static readonly string dismiss = $"/api/spaces/{SpaceId}/threads/{threadId}/messages/{messageId}/outreach/dismiss";

    #endregion

    #region What It Offers

    [Fact]
    public void Every_outreach_message_is_labelled_and_offers_the_two_quiet_chips()
    {
        var card = Card(new("heads_up", "sent", null, null));

        card.Label.Should().Be("On its own");
        card.UsefulLabel.Should().Be("Useful");
        card.LessOfThisLabel.Should().Be("Less of this");
        card.ShowsChips.Should().BeTrue();
        card.ShowsDismissals.Should().BeFalse("only an open loop can be put down");
        card.ShowsOpenDraft.Should().BeFalse();
        card.Line.Should().BeNull();
    }

    [Fact]
    public void An_open_loop_also_offers_not_now_and_stop_reminding_me()
    {
        var card = Card(new("open_loop", "sent", null, null));

        card.ShowsDismissals.Should().BeTrue();
        card.NotNowLabel.Should().Be("Not now");
        card.StopRemindingLabel.Should().Be("Stop reminders");
        card.NotNowName.Should().Contain("Not now");
        card.StopRemindingName.Should().Contain("Stop reminding me");
    }

    [Fact]
    public void A_prepared_draft_links_to_the_conversation_that_holds_its_approval_card()
    {
        var card = Card(new("draft_ready", "sent", null, draftThread));

        card.ShowsOpenDraft.Should().BeTrue();
        card.DraftAddress.Should().Be($"/talk/{botId}/side/{draftThread}");
    }

    #endregion

    #region Approval

    [Theory]
    [InlineData(true, "Approved")]
    [InlineData(false, "Denied")]
    public async Task A_decision_is_sent_once_and_a_cached_pending_state_does_not_take_it_back(bool approved, string status)
    {
        var request = new OutreachApprovalResponse(Guid.CreateVersion7(), "pending", """{"query":"sample"}""");
        var stored = new OutreachResponse("draft_ready", "sent", null, draftThread, request);
        var card = Card(stored);
        var address = $"/api/spaces/{SpaceId}/tool-calls/{request.ToolCallId}/decision";
        Server.Answer("POST", address, new { });
        var gate = Server.Hold("POST", address);

        card.ApprovalArguments.Should().Be(request.Arguments);
        var deciding = card.Decide(approved);
        await card.Decide(!approved);
        card.CanDecide.Should().BeFalse();
        gate.SetResult();
        await deciding;

        card.ApplyStored(stored);
        card.ApprovalState.Should().Be(status);
        card.ShowsDecisions.Should().BeFalse();
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("approved").GetBoolean().Should().Be(approved);
    }

    [Fact]
    public void A_decision_made_in_the_side_chat_replaces_the_pending_approval()
    {
        var request = new OutreachApprovalResponse(Guid.CreateVersion7(), "pending", "{}");
        var stored = new OutreachResponse("draft_ready", "sent", null, draftThread, request);
        var card = Card(stored);

        card.ApplyStored(stored with { Approval = request with { State = "denied" } });

        card.ApprovalState.Should().Be("Denied");
        card.ShowsDecisions.Should().BeFalse();
    }

    #endregion

    #region Feedback

    [Fact]
    public async Task Useful_is_saved_chosen_and_taken_back_by_pressing_it_again()
    {
        var card = Card(new("heads_up", "sent", null, null));
        Server.Answer("PUT", feedback, new OutreachResponse("heads_up", "sent", "useful", null));
        var gate = Server.Hold("PUT", feedback);

        var saving = card.Useful();

        card.Phase.Should().Be(OutreachPhase.Sending);
        card.ChipsEnabled.Should().BeFalse("a press that is on its way cannot be pressed twice");
        gate.SetResult();
        await saving;

        card.IsUseful.Should().BeTrue();
        card.UsefulName.Should().Contain("chosen");
        card.Announcement.Should().Be("Marked useful");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("feedback").GetString().Should().Be("useful");

        Server.Answer("PUT", feedback, new OutreachResponse("heads_up", "sent", null, null));
        await card.Useful();

        card.IsUseful.Should().BeFalse();
        Server.Requests.Last().Body.Should().Contain("\"feedback\":null");
    }

    [Fact]
    public async Task Less_of_this_replaces_useful_and_is_saved_as_the_other_answer()
    {
        var card = Card(new("heads_up", "sent", "useful", null));
        Server.Answer("PUT", feedback, new OutreachResponse("heads_up", "sent", "less_of_this", null));

        await card.LessOfThis();

        card.IsLessOfThis.Should().BeTrue();
        card.IsUseful.Should().BeFalse();
        card.Announcement.Should().Be("You will hear less of this");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("feedback").GetString().Should().Be("less_of_this");
    }

    [Fact]
    public async Task A_failed_answer_brings_the_chips_back_with_the_reason()
    {
        var card = Card(new("heads_up", "sent", null, null));
        Server.Refuse("PUT", feedback, HttpStatusCode.Conflict, "The answer could not be saved.");

        await card.Useful();

        card.Phase.Should().Be(OutreachPhase.CouldNotSave);
        card.ChipsEnabled.Should().BeTrue();
        card.ShowsChips.Should().BeTrue();
        card.IsUseful.Should().BeFalse("nothing was chosen");
        card.Problem.Should().Be("The answer could not be saved.");
    }

    #endregion

    #region Putting It Down

    [Fact]
    public async Task Not_now_collapses_the_row_to_one_line_and_asks_the_server_not_to_mute_the_topic()
    {
        var card = Card(new("open_loop", "sent", null, null));
        Server.Answer("POST", dismiss, new OutreachResponse("open_loop", "dismissed", null, null));

        await card.NotNow();

        card.Phase.Should().Be(OutreachPhase.PutDown);
        card.Line.Should().Be("Not raised again unless it changes");
        card.ShowsChips.Should().BeFalse();
        card.Announcement.Should().Be("Not raised again unless it changes");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("stopReminding").GetBoolean().Should().BeFalse();
    }

    [Fact]
    public async Task Stop_reminding_me_asks_the_server_to_mute_the_topic()
    {
        var card = Card(new("open_loop", "sent", null, null));
        Server.Answer("POST", dismiss, new OutreachResponse("open_loop", "dismissed", null, null));

        await card.StopReminding();

        card.Phase.Should().Be(OutreachPhase.Muted);
        card.Line.Should().Be("You will not hear about this topic again");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("stopReminding").GetBoolean().Should().BeTrue();
    }

    [Fact]
    public void A_stored_dismissal_is_shown_as_its_line_and_a_draft_link_goes_with_it()
    {
        var card = Card(new("open_loop", "dismissed", null, null));

        card.Phase.Should().Be(OutreachPhase.PutDown);
        card.Line.Should().NotBeNull();
        card.ShowsChips.Should().BeFalse();
        card.Announcement.Should().BeNull("a stored read is not announced");
        Card(new("draft_ready", "dismissed", null, draftThread)).ShowsOpenDraft.Should().BeFalse();
        Server.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_cached_message_does_not_reverse_a_press_that_is_on_its_way_or_a_muted_topic()
    {
        var card = Card(new("open_loop", "sent", null, null));
        Server.Answer("POST", dismiss, new OutreachResponse("open_loop", "dismissed", null, null));
        await card.StopReminding();

        card.ApplyStored(new("open_loop", "sent", null, null));

        card.Phase.Should().Be(OutreachPhase.Muted);
    }

    #endregion

    #region Samples

    [Fact]
    public async Task A_gallery_sample_changes_the_row_and_calls_no_server()
    {
        var card = OutreachCardViewModel.Sample(OutreachPhase.Open, "open_loop");

        await card.Useful();
        await card.NotNow();

        card.Phase.Should().Be(OutreachPhase.PutDown);
        Server.Requests.Should().BeEmpty();
    }

    #endregion

    #region Test Data And Calls

    private OutreachCardViewModel Card(OutreachResponse stored) =>
        new(Server.CreateApi(), SpaceId, botId, threadId, messageId, stored, NullLogger.Instance);

    #endregion
}
