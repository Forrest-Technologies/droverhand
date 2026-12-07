namespace Drover.Native.Checks;

/// <summary>
/// The run the check bot holds for the stop step. The model says <see cref="Started"/> and then holds the call until
/// the run is stopped. The app's check waits for those words before it presses Stop, so the run is stopped while it
/// is at work on its model call and not before it reached it. Stopped any earlier, the run would leave its held turn
/// to the next message, whose run would then hold in its place.
/// </summary>
internal static class HeldRun
{
    #region Constants

    public const string Request = "hold this run";

    public const string Started = "Working on the held run.";

    #endregion
}
