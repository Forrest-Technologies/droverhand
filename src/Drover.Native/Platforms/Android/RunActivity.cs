namespace Drover.Native.Platform;

internal sealed class RunActivity
{
    #region Private Fields

    private Guid? current;

    private string? shown;

    #endregion

    #region Public Methods

    public void Update(Guid? thread, LiveEdge? edge)
    {
        var phase = edge switch
        {
            LiveEdge.Writing => "Writing",
            LiveEdge.Tool => "In tool",
            LiveEdge.Waiting => "Waiting",
            null => null,
            _ => "Working",
        };
        if (current is { } previous && previous != thread && shown is not null)
        {
            AndroidNotifications.ShowProgress(previous, null);
        }

        if (thread is { } id && (current != thread || phase != shown))
        {
            AndroidNotifications.ShowProgress(id, phase);
        }

        shown = phase;
        current = thread;
    }

    #endregion
}
