namespace Drover.Ui.Chat;

/// <summary>
/// Where the list rests while a reader follows a reply. By default the list stops with the
/// reply's first line at the top of the view once the reply has grown long enough to reach it, and it only ever moves
/// forward to get there.
/// </summary>
public static class ReplyViewport
{
    /// <summary>
    /// The offset to rest at with the reply's top at the top of the view, or nothing while the list should keep
    /// following the foot. <paramref name="forget"/> is true when the reply's top is already above the view: resting
    /// there would move the reader back, so the reply is followed to its end instead.
    /// </summary>
    public static double? RestAt(
        double offset,
        double replyTop,
        double scrollableHeight,
        double slack,
        out bool forget,
        ReplyScroll scrolling = ReplyScroll.PauseAtStart)
    {
        forget = offset - replyTop > slack;
        if (scrolling is ReplyScroll.FollowLatest)
        {
            return null;
        }

        return !forget && replyTop <= scrollableHeight ? replyTop : null;
    }
}
