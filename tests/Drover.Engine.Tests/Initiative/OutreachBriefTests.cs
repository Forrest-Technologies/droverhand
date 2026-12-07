namespace Drover.Engine.Tests.Initiative;

/// <summary>The words of a morning brief: fixed headings, the lines under them, and nothing at all when there is nothing to say.</summary>
public sealed class OutreachBriefTests
{
    #region Words

    [Fact]
    public void A_brief_with_nothing_under_any_heading_is_not_a_message()
    {
        OutreachBrief.Compose([], [], [], []).Should().BeNull();
    }

    [Fact]
    public void A_brief_names_each_section_that_has_lines_in_its_own_order_and_leaves_the_rest_out()
    {
        var text = OutreachBrief.Compose(["Ten: sample review"], ["Approve the sample reply"], [], ["Book the sample flights"]);

        text.Should().NotBeNull();
        text.Should().Be(
            "Your morning brief.\n\nToday\n- Ten: sample review\n\nNeeds you\n- Approve the sample reply\n\nSuggestions\n- Book the sample flights");
        text.Should().NotContain("Prepared overnight");
    }

    [Fact]
    public void A_brief_with_only_what_was_prepared_is_still_a_message()
    {
        OutreachBrief.Compose([], [], ["A sample draft"], []).Should().Contain("Prepared overnight").And.Contain("- A sample draft");
    }

    [Theory]
    [InlineData(10, "a moment")]
    [InlineData(120, "2 minutes")]
    [InlineData(2 * 60 * 60, "2 hours")]
    [InlineData(3 * 24 * 60 * 60, "3 days")]
    public void How_long_a_call_has_waited_is_said_in_the_largest_unit_that_fits(int seconds, string expected) =>
        OutreachBrief.Waited(TimeSpan.FromSeconds(seconds)).Should().Be(expected);

    #endregion
}
