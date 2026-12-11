#if DROVER_LIVE_ACTIVITY
namespace Drover.Native.Platform;

internal sealed class RunActivity
{
    #region Private Fields

    private static int nextId;

    private readonly int id = Interlocked.Increment(ref nextId);

    private int shown;

    #endregion

    #region Public Methods

    public void Update(Guid? thread, LiveEdge? edge)
    {
        var phase = thread is null ? 0 : edge switch
        {
            null => 0,
            LiveEdge.Writing => 2,
            LiveEdge.Tool => 3,
            LiveEdge.Waiting => 4,
            _ => 1,
        };
        if (phase != shown)
        {
            SetPhase(id, phase);
            shown = phase;
        }
    }

    #endregion

    #region Native Calls

    [DllImport("@rpath/DroverStatus.framework/DroverStatus", EntryPoint = "drover_set_phase")]
    private static extern void SetPhase(int id, int phase);

    #endregion
}
#endif
