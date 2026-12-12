namespace Drover.Client.Tests;

public sealed class PlayUpdatePromptTests
{
    #region Public Methods

    [Theory]
    [InlineData(false, 42, 86399, false)]
    [InlineData(false, 42, 86400, true)]
    [InlineData(false, 42, -1, true)]
    [InlineData(false, 43, 1, true)]
    [InlineData(true, 42, 1, true)]
    public void Only_a_repeat_offer_waits_a_day(bool interrupted, int version, long elapsed, bool expected)
    {
        var prompt = new PlayUpdatePrompt();
        var visit = prompt.Resume();

        prompt.ShouldStart(visit, interrupted, version, 42, 100, 100 + elapsed).Should().Be(expected);
    }

    [Fact]
    public void A_late_answer_cannot_launch_over_another_screen_or_a_later_visit()
    {
        var prompt = new PlayUpdatePrompt();
        var first = prompt.Resume();
        prompt.Pause();

        prompt.ShouldStart(first, true, 42, 42, 100, 101).Should().BeFalse();
        var next = prompt.Resume();
        prompt.ShouldStart(first, false, 43, 42, 100, 101).Should().BeFalse();
        prompt.ShouldStart(next, true, 42, 42, 100, 101).Should().BeTrue();
    }

    #endregion
}
