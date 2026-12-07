namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// The suggested rule card against a stand-in server. Every name and sentence is a sample.
/// </summary>
public sealed class RuleSuggestionCardViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly Guid suggestionId = Guid.Parse("0196f1a0-0000-7000-8000-000000000010");

    private static readonly Guid messageId = Guid.Parse("0196f1a0-0000-7000-8000-000000000011");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000012");

    private static readonly Guid ruleId = Guid.Parse("0196f1a0-0000-7000-8000-000000000013");

    private static readonly string answer = $"/api/spaces/{SpaceId}/rule-suggestions/{suggestionId}/answer";

    private static readonly string definition = $"/api/spaces/{SpaceId}/bots/{botId}/definition";

    #endregion

    #region Public Methods

    [Fact]
    public async Task Yes_becomes_rule_added()
    {
        var card = Card();
        Server.Answer("POST", answer, Waiting() with { Status = "added", RuleId = ruleId });
        var gate = Server.Hold("POST", answer);

        var adding = card.Yes();

        card.Phase.Should().Be(RuleSuggestionPhase.Adding);
        card.Caption.Should().Be(RuleSuggestionCardViewModel.AddingCaption);
        card.ButtonsEnabled.Should().BeFalse();
        card.YesIsPrimary.Should().BeFalse();
        gate.SetResult();
        await adding;

        card.Phase.Should().Be(RuleSuggestionPhase.Added);
        card.Line.Should().Be("Rule added");
        card.ShowsButtons.Should().BeFalse();
        card.Announcement.Should().Be("Rule added");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("answer").GetString().Should().Be("yes");
    }

    [Fact]
    public async Task Yes_for_all_bots_adds_the_rule_for_every_bot_and_points_at_the_rules_screen()
    {
        var card = Card();
        Server.Answer("POST", answer, Waiting() with { Status = "added", RuleId = ruleId, AllBots = true });

        card.ForChoices.Select(choice => choice.Label).Should().Equal(card.BotName, "All bots");
        card.ForChoice.Should().Be(RuleSuggestionCardViewModel.ForBot, "a suggestion is for the bot it came from until the person chooses");
        card.ChooseFor(RuleSuggestionCardViewModel.ForAll);
        card.Header.Should().Be("Add this as a rule for all bots?");
        await card.Yes();

        var sent = JsonElement.Parse(Server.Requests.Single().Body);
        sent.GetProperty("answer").GetString().Should().Be("yes");
        sent.GetProperty("allBots").GetBoolean().Should().BeTrue();
        card.Line.Should().Be("Rule added for all bots");
        card.RulesAddress.Should().Be(Addresses.Rules);
        card.OpenRules.Should().Be("Open the rules for all bots");
    }

    [Fact]
    public void A_suggestion_read_back_after_it_was_added_for_all_bots_still_says_so_and_opens_the_rules_screen()
    {
        var card = Card(Waiting() with { Status = "added", RuleId = ruleId, AllBots = true });

        card.Line.Should().Be("Rule added for all bots");
        card.RulesAddress.Should().Be(Addresses.Rules);
    }

    [Fact]
    public async Task No_becomes_rule_not_added()
    {
        var card = Card();
        Server.Answer("POST", answer, Waiting() with { Status = "declined" });

        await card.No();

        card.Phase.Should().Be(RuleSuggestionPhase.NotAdded);
        card.Line.Should().Be("Rule not added");
        card.ShowsButtons.Should().BeFalse();
        card.ShowsAddAfterAll.Should().BeTrue();
        card.ShowsStop.Should().BeTrue();
        card.Announcement.Should().Be("Rule not added");
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("answer").GetString().Should().Be("no");
    }

    [Fact]
    public async Task A_failed_add_brings_the_buttons_back_with_the_reason()
    {
        var card = Card();
        Server.Refuse("POST", answer, HttpStatusCode.Conflict, "The rule could not be saved.");

        await card.Yes();

        card.Phase.Should().Be(RuleSuggestionPhase.CouldNotAdd);
        card.ShowsButtons.Should().BeTrue();
        card.ButtonsEnabled.Should().BeTrue();
        card.YesIsPrimary.Should().BeTrue();
        card.Problem.Should().Be("The rule could not be saved.");
        card.Announcement.Should().Be("The rule could not be saved.");
    }

    [Fact]
    public void A_stored_decision_is_shown_as_its_line_not_as_buttons()
    {
        var added = Card(Waiting() with { Status = "added", RuleId = ruleId });
        var declined = Card(Waiting() with { Status = "declined" });

        added.Phase.Should().Be(RuleSuggestionPhase.Added);
        added.Line.Should().Be("Rule added");
        added.ShowsButtons.Should().BeFalse();
        added.Announcement.Should().BeNull();
        declined.Phase.Should().Be(RuleSuggestionPhase.NotAdded);
        declined.Line.Should().Be("Rule not added");
        declined.ShowsButtons.Should().BeFalse();
        Server.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_cached_waiting_message_does_not_reverse_a_declined_answer()
    {
        var card = Card();
        Server.Answer("POST", answer, Waiting() with { Status = "declined" });

        await card.No();
        card.ApplyStored(Waiting());

        card.Phase.Should().Be(RuleSuggestionPhase.NotAdded);
        card.Line.Should().Be("Rule not added");
        card.ShowsButtons.Should().BeFalse();
    }

    [Fact]
    public async Task Cached_messages_do_not_reverse_an_added_rule()
    {
        var card = Card(Waiting() with { Status = "declined" });
        Server.Answer("POST", answer, Waiting() with { Status = "added", RuleId = ruleId });

        await card.AddAfterAll();
        card.ApplyStored(Waiting() with { Status = "declined" });
        card.ApplyStored(Waiting());

        card.Phase.Should().Be(RuleSuggestionPhase.Added);
        card.ShowsButtons.Should().BeFalse();
    }

    [Fact]
    public async Task A_cached_decline_does_not_interrupt_add_it_after_all()
    {
        var card = Card(Waiting() with { Status = "declined" });
        Server.Answer("POST", answer, Waiting() with { Status = "added", RuleId = ruleId });
        var gate = Server.Hold("POST", answer);

        var adding = card.AddAfterAll();
        card.ApplyStored(Waiting() with { Status = "declined" });

        card.Phase.Should().Be(RuleSuggestionPhase.Adding);
        card.ButtonsEnabled.Should().BeFalse();
        gate.SetResult();
        await adding;

        card.Phase.Should().Be(RuleSuggestionPhase.Added);
    }

    [Fact]
    public async Task Add_it_after_all_adds_the_rule()
    {
        var card = Card(Waiting() with { Status = "declined" });
        Server.Answer("POST", answer, Waiting() with { Status = "added", RuleId = ruleId });

        await card.AddAfterAll();

        card.Phase.Should().Be(RuleSuggestionPhase.Added);
        card.Line.Should().Be("Rule added");
        card.ShowsAddAfterAll.Should().BeFalse();
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("answer").GetString().Should().Be("yes");
    }

    [Fact]
    public async Task A_closed_suggestion_says_why()
    {
        var stored = Card(Waiting() with { Status = "closed", ClosedReason = RuleSuggestionCardViewModel.BotRemoved });

        stored.Phase.Should().Be(RuleSuggestionPhase.Closed);
        stored.Line.Should().Be("Rule not added");
        stored.ShowsButtons.Should().BeFalse();
        stored.Why.Should().Be(RuleSuggestionCardViewModel.BotRemovedSentence);
        stored.Announcement.Should().BeNull();

        var live = Card();
        Server.Refuse("POST", answer, HttpStatusCode.Conflict, RuleSuggestionCardViewModel.NoLongerEditorSentence);

        await live.Yes();

        live.Phase.Should().Be(RuleSuggestionPhase.Closed);
        live.Why.Should().Be(RuleSuggestionCardViewModel.NoLongerEditorSentence);
        live.ShowsButtons.Should().BeFalse();
        live.Announcement.Should().Be("Rule not added");
    }

    [Fact]
    public async Task Stop_suggesting_rules_for_the_bot_says_so()
    {
        var card = Card(Waiting() with { Status = "declined" });
        Server.Answer("PUT", definition, Detail());

        await card.StopSuggesting();

        card.Phase.Should().Be(RuleSuggestionPhase.NotAdded);
        card.ShowsStop.Should().BeFalse();
        card.StoppedLine.Should().Be("DroverHand will not suggest rules for Scout.");
        card.Announcement.Should().Be(card.StoppedLine);
        JsonElement.Parse(Server.Requests.Single().Body).GetProperty("suggestRules").GetBoolean().Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private RuleSuggestionCardViewModel Card(RuleSuggestionResponse? suggestion = null) =>
        new(Server.CreateApi(), SpaceId, suggestion ?? Waiting(), "Scout", NullLogger.Instance);

    private static RuleSuggestionResponse Waiting() =>
        new(
            suggestionId,
            messageId,
            botId,
            "Always ask me before sending an email.",
            "Before a tool that changes something. Asks you.",
            "waiting");

    private static BotDetail Detail() =>
        new(
            botId,
            "Scout",
            "scout",
            new BotAvatarBody(null, null),
            string.Empty,
            string.Empty,
            Guid.NewGuid(),
            "sample-plain",
            new ModelSettingsBody(null, null, null, "off", false),
            new MemorySettingsBody(false, "summarization", null, null),
            "private",
            new SandboxSettingsBody("off", [], null),
            [],
            "active",
            null,
            0,
            new BuildLimitsBody(null, null),
            new RunLimitsBody(null, null, null),
            null,
            null,
            SuggestRules: false);

    #endregion
}
