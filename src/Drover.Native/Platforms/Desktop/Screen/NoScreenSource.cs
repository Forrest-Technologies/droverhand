namespace Drover.Native.Platform;

/// <summary>
/// The screen of a build that has no driver for it: nothing can be offered, so the app shows nothing about the
/// screen and its connectors report none. The driver of docs/architecture/22-your-own-computer.md takes its place.
/// </summary>
internal sealed class NoScreenSource : IScreenSource
{
    #region Interface Implementations

    public bool EscStops => false;

    public Task<ScreenReadiness> Check(CancellationToken cancellationToken) => Task.FromResult(ScreenReadiness.NotInThisBuild);

    public Task<IScreen> Start(Action stop, CancellationToken cancellationToken) =>
        throw new NotSupportedException("This build has no screen to start.");

    #endregion
}
