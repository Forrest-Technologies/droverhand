namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The Rules screen against a stand-in server: the rules for all bots it lists and what each says about itself, the
/// starters and the form writing to the space rather than a bot, the lock, and what a member is shown. Every rule
/// here is a sample.
/// </summary>
public sealed class RulesViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string rules = $"/api/spaces/{SpaceId}/rules";

    private static readonly Guid ruleId = Guid.Parse("0196f1a0-0000-7000-8000-000000000031");

    private static readonly Guid otherBot = Guid.Parse("0196f1a0-0000-7000-8000-000000000032");

    #endregion

    #region Public Methods

    [Fact]
    public async Task An_owner_sees_each_rule_for_all_bots_with_how_many_bots_it_is_off_for()
    {
        var locked = Rule("Sample locked rule") with { Locked = true };
        var offForOne = Rule("Sample rule off for one bot") with { Id = Guid.Parse("0196f1a0-0000-7000-8000-000000000033"), OffFor = [otherBot] };
        Answer(locked, offForOne);
        var screen = Make<RulesViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Ready);
        screen.NoRulesShown.Should().BeFalse();
        var part = screen.Part;
        part.ForAllBots.Should().BeTrue();
        part.IntroShown.Should().BeFalse("the screen's own paragraph says what these rules are");
        part.OwnTitle.Should().Be("Rules for all bots");
        part.Own.Select(rule => rule.Name).Should().Equal("Sample locked rule", "Sample rule off for one bot");
        part.Inherited.Should().BeEmpty("on the Rules screen each rule is the screen's own, with its controls");
        RulesSectionViewModel.SpaceBadges(locked).Should().BeEmpty("the lock is its own switch, not a badge as well");
        RulesSectionViewModel.SpaceBadges(offForOne).Should().Equal("Off for 1 bot");
        part.SentenceFieldShown.Should().BeFalse("a rule for all bots is not written as a sentence yet");
        part.TryShown.Should().BeFalse("a sample is tried from a bot's Rules section, where the bot's tools are known");
        part.CanSwitchForBot(offForOne).Should().BeFalse("a rule is let off for one bot from that bot's editor");
    }

    [Fact]
    public async Task A_space_with_no_rules_for_all_bots_says_so_and_a_starter_adds_one_for_every_bot()
    {
        Answer();
        var starter = RuleStarters.For("UTC")[0];
        Server.Answer("POST", rules, Rule(starter.Label));
        var screen = Make<RulesViewModel>();
        await screen.Open();

        screen.NoRulesShown.Should().BeTrue();
        await screen.Part.AddStarter(starter);

        Server.Requests.Should().Contain(request => request.Method == "POST" && request.Path == rules);
        Server.Requests.Should().NotContain(request => request.Path.Contains("/bots/"), "a rule for all bots belongs to no bot");
        screen.Part.Own.Should().ContainSingle();
        screen.NoRulesShown.Should().BeFalse();
    }

    [Fact]
    public async Task A_rule_for_all_bots_names_a_kind_of_tool_but_never_one_bots_tools()
    {
        Answer();
        var screen = Make<RulesViewModel>();
        await screen.Open();
        var part = screen.Part;

        part.Add();

        part.ConditionChoices(part.Draft!.Conditions[0]).Select(choice => choice.Value).Should().Contain("tool_kind").And.NotContain("tool_is");
    }

    [Fact]
    public async Task Locking_a_rule_sends_the_lock_and_a_change_keeps_it()
    {
        var rule = Rule("Sample rule");
        Answer(rule);
        Server.Answer("PUT", $"{rules}/{ruleId}", rule with { Locked = true });
        var screen = Make<RulesViewModel>();
        await screen.Open();
        var part = screen.Part;

        await part.SwitchLock(rule, locked: true);
        var lockSent = JsonElement.Parse(Server.Requests.Last().Body).GetProperty("locked").GetBoolean();
        await part.SwitchRule(part.Own[0], on: false);
        var switchSent = JsonElement.Parse(Server.Requests.Last().Body).GetProperty("locked").GetBoolean();

        lockSent.Should().BeTrue();
        switchSent.Should().BeTrue("switching a locked rule off for every bot keeps it locked");
        part.Announcement.Should().NotBeNull();
    }

    [Fact]
    public async Task A_member_is_told_who_writes_the_rules_and_nothing_is_asked_of_the_server()
    {
        Answer(role: "member");
        var screen = Make<RulesViewModel>();

        await screen.Open();

        screen.State.Should().Be(ProjectScreenState.Ready);
        screen.CanManage.Should().BeFalse();
        RulesViewModel.MemberNote.Should().StartWith("Owners and admins write the rules for all bots.");
        Server.Requests.Should().NotContain(request => request.Path.StartsWith(rules), "the rules for all bots are for owners and admins");
    }

    #endregion

    #region Private Methods

    private void Answer(params BotRuleResponse[] stored) => Answer("owner", stored);

    private void Answer(string role, params BotRuleResponse[] stored)
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = role }] });
        Server.Answer("GET", $"{rules}/options", new BotRuleOptions(false));
        Server.Answer("GET", rules, stored);
    }

    // As the server sends it: a rule for all bots is inherited by every bot.
    private static BotRuleResponse Rule(string name) =>
        new(ruleId, null, string.Empty, true, name, true, 0, RuleWords.BeforeTool, "ask", [new RuleConditionBody("tool_kind") { ToolKinds = ["write"] }])
        {
            AllBots = true,
        };

    #endregion
}
