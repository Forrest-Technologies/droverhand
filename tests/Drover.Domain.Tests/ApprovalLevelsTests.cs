namespace Drover.Domain.Tests;

/// <summary>How the deployment, the space and a bot narrow to one approval level, and what each level holds for a person.</summary>
public sealed class ApprovalLevelsTests
{
    #region Effective

    [Fact]
    public void A_bot_without_its_own_level_follows_the_space()
    {
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, null, [], ApprovalLevel.NeverAsk).Should().Be(ApprovalLevel.NeverAsk);
    }

    [Fact]
    public void A_bot_with_its_own_level_keeps_it_whatever_the_unlocked_space_says()
    {
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, ApprovalLevel.AskBeforeWrites, [], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeWrites);
        ApprovalLevels.Effective(ApprovalLevel.AskBeforeWrites, false, ApprovalLevel.NeverAsk, [], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.NeverAsk);
    }

    [Fact]
    public void A_locked_space_keeps_a_looser_bot_at_the_space_level_and_lets_a_stricter_one_stay_stricter()
    {
        ApprovalLevels.Effective(ApprovalLevel.AskBeforeRisky, true, ApprovalLevel.NeverAsk, [], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeRisky);
        ApprovalLevels.Effective(ApprovalLevel.AskBeforeRisky, true, ApprovalLevel.AskBeforeWrites, [], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeWrites);
    }

    [Theory]
    [InlineData(ApprovalLevel.NeverAsk, false, null)]
    [InlineData(ApprovalLevel.AskBeforeWrites, false, ApprovalLevel.NeverAsk)]
    [InlineData(ApprovalLevel.NeverAsk, true, ApprovalLevel.NeverAsk)]
    [InlineData(ApprovalLevel.AskBeforeRisky, false, ApprovalLevel.AskBeforeRisky)]
    public void Nothing_a_space_or_a_bot_sets_is_looser_than_the_deployment_floor(ApprovalLevel space, bool locked, ApprovalLevel? bot)
    {
        ApprovalLevels.Effective(space, locked, bot, [], ApprovalLevel.AskBeforeWrites).Should().Be(ApprovalLevel.AskBeforeWrites);
    }

    [Fact]
    public void A_value_that_is_not_a_level_counts_as_the_strictest()
    {
        ApprovalLevels.Effective((ApprovalLevel)99, false, null, [], ApprovalLevel.NeverAsk).Should().Be(ApprovalLevel.AskBeforeWrites);
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, null, [], (ApprovalLevel)99).Should().Be(ApprovalLevel.AskBeforeWrites);
    }

    #endregion

    #region Ancestors

    [Fact]
    public void A_bot_is_never_looser_than_any_bot_above_it()
    {
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, ApprovalLevel.NeverAsk, [ApprovalLevel.AskBeforeRisky, ApprovalLevel.NeverAsk], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeRisky);
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, null, [ApprovalLevel.NeverAsk, ApprovalLevel.AskBeforeWrites], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeWrites, "the grandparent is stricter than the parent");
    }

    [Fact]
    public void An_ancestor_that_follows_the_space_counts_at_the_space_level_and_a_stricter_child_stays_stricter()
    {
        ApprovalLevels.Effective(ApprovalLevel.AskBeforeRisky, false, ApprovalLevel.NeverAsk, [null], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeRisky);
        ApprovalLevels.Effective(ApprovalLevel.NeverAsk, false, ApprovalLevel.AskBeforeWrites, [ApprovalLevel.NeverAsk], ApprovalLevel.NeverAsk)
            .Should().Be(ApprovalLevel.AskBeforeWrites);
    }

    #endregion

    #region Needs A Person

    [Theory]
    [InlineData(ToolRisk.Contained)]
    [InlineData(ToolRisk.Risky)]
    [InlineData(ToolRisk.Unstated)]
    public void Asking_before_writes_holds_every_call_for_a_person(ToolRisk risk)
    {
        ApprovalLevels.NeedsPerson(ApprovalLevel.AskBeforeWrites, risk).Should().BeTrue();
    }

    [Fact]
    public void Asking_before_risky_actions_holds_risky_tools_and_tools_with_no_mark()
    {
        ApprovalLevels.NeedsPerson(ApprovalLevel.AskBeforeRisky, ToolRisk.Contained).Should().BeFalse();
        ApprovalLevels.NeedsPerson(ApprovalLevel.AskBeforeRisky, ToolRisk.Risky).Should().BeTrue();
        ApprovalLevels.NeedsPerson(ApprovalLevel.AskBeforeRisky, ToolRisk.Unstated).Should().BeTrue();
        ApprovalLevels.NeedsPerson(ApprovalLevel.AskBeforeRisky, (ToolRisk)99).Should().BeTrue();
    }

    [Fact]
    public void Never_asking_holds_nothing_and_an_unknown_level_holds_everything()
    {
        ApprovalLevels.NeedsPerson(ApprovalLevel.NeverAsk, ToolRisk.Risky).Should().BeFalse();
        ApprovalLevels.NeedsPerson((ApprovalLevel)99, ToolRisk.Contained).Should().BeTrue();
    }

    #endregion

    #region Names

    [Fact]
    public void Every_level_reads_back_from_its_name_and_an_unknown_name_is_none()
    {
        ApprovalLevels.All.Select(level => ApprovalLevels.Parse(ApprovalLevels.Name(level))).Should().Equal(ApprovalLevels.All.Cast<ApprovalLevel?>());
        ApprovalLevels.Parse("sometimes").Should().BeNull();
        ApprovalLevels.Parse(ApprovalLevels.FollowSpaceName).Should().BeNull();
    }

    [Fact]
    public void The_levels_are_listed_strictest_first()
    {
        ApprovalLevels.All.Should().BeInAscendingOrder();
        ApprovalLevels.Strictest(ApprovalLevel.NeverAsk, ApprovalLevel.AskBeforeRisky).Should().Be(ApprovalLevel.AskBeforeRisky);
    }

    #endregion
}
