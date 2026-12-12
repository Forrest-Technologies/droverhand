namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// A reader following the foot while a reply is written is never moved back up the conversation.
/// </summary>
public sealed class ReplyViewportTests
{
    #region Public Methods

    [Fact]
    public void A_reply_still_wholly_in_view_keeps_following_the_foot()
    {
        ReplyViewport.RestAt(offset: 4000, replyTop: 4300, scrollableHeight: 4000, slack: 2, out var forget).Should().BeNull();

        forget.Should().BeFalse();
    }

    [Fact]
    public void A_reply_that_grew_past_the_view_rests_with_its_top_at_the_top_which_is_forward()
    {
        var rest = ReplyViewport.RestAt(offset: 4000, replyTop: 4300, scrollableHeight: 4500, slack: 2, out var forget);

        rest.Should().Be(4300);
        forget.Should().BeFalse();
    }

    [Fact]
    public void A_reply_whose_words_came_after_work_that_filled_the_view_is_followed_and_never_gone_back_to()
    {
        var rest = ReplyViewport.RestAt(offset: 4000, replyTop: 3600, scrollableHeight: 4050, slack: 2, out var forget);

        rest.Should().BeNull();
        forget.Should().BeTrue();
    }

    [Fact]
    public void Following_the_latest_words_continues_past_the_same_first_line()
    {
        var rest = ReplyViewport.RestAt(4000, 4300, 4500, 2, out var forget, ReplyScroll.FollowLatest);

        rest.Should().BeNull();
        forget.Should().BeFalse();
    }

    #endregion
}
