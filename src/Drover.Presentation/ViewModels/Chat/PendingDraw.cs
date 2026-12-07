namespace Drover.Presentation.ViewModels.Chat;

/// <summary>
/// One drawing of a screen waiting on the interface's thread at a time. A run's events can come faster than a phone
/// draws, and each drawing works the screen out again from the state as it is then, so a change that comes while one
/// waits is drawn by that one instead of queueing another.
/// </summary>
internal sealed class PendingDraw(IUiThread ui, Action draw)
{
    #region Private Fields

    // 1 while a drawing is posted and has not started.
    private int pending;

    #endregion

    #region Public Methods

    /// <summary>Asks for a drawing, unless one already waits. A change made while one draws asks for the next.</summary>
    public void Request()
    {
        if (Interlocked.Exchange(ref pending, 1) == 1)
        {
            return;
        }

        ui.Post(() =>
        {
            Volatile.Write(ref pending, 0);
            draw();
        });
    }

    #endregion
}
