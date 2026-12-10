namespace Drover.Native.Desktop.Tests;

/// <summary>
/// A screen source for tests: it answers what the test set as this computer's readiness, and starts a sample screen
/// with one window of a sample app. Nothing here touches a real screen.
/// </summary>
internal sealed class SampleScreenSource : IScreenSource
{
    #region Properties

    public ScreenReadiness Readiness { get; set; } = ScreenReadiness.Ready;

    /// <summary>Makes the next start fail, as a driver that does not answer would.</summary>
    public bool FailsToStart { get; set; }

    public List<SampleScreen> Started { get; } = [];

    /// <summary>What the source was given to call when the person presses the stop key.</summary>
    public Action? Stop { get; private set; }

    /// <summary>Makes the next start refuse in these words, as a driver that is not the pinned file does.</summary>
    public string? Refuses { get; set; }

    /// <summary>Each time the source was told to hold the stop key or to let it go, in order.</summary>
    public List<bool> Held { get; } = [];

    #endregion

    #region Interface Implementations

    public bool EscStops { get; set; }

    public Task<ScreenReadiness> Check(CancellationToken cancellationToken) => Task.FromResult(Readiness);

    public Task<IScreen> Start(Action stop, CancellationToken cancellationToken)
    {
        if (FailsToStart)
        {
            throw new InvalidOperationException("A sample driver that did not answer.");
        }

        if (Refuses is not null)
        {
            throw new ScreenStartException(Refuses);
        }

        Stop = stop;
        Started.Add(new SampleScreen());
        return Task.FromResult<IScreen>(Started[^1]);
    }

    public void Hold(bool held) => Held.Add(held);

    #endregion
}


/// <summary>A sample screen: one open window of a sample mail app, where every action is done in the background.</summary>
internal sealed class SampleScreen : IScreen, IDisposable
{
    #region Constants

    public const string Window = "w-sample-mail";

    public const string App = "Sample mail";

    public const string AppId = "com.sample.mail";

    #endregion

    #region Properties

    public bool Disposed { get; private set; }

    public int Clicks { get; private set; }

    #endregion

    #region Interface Implementations

    public Task<ScreenSize> Size(CancellationToken cancellationToken) => Task.FromResult(new ScreenSize(1920, 1080));

    public Task<bool> Locked(CancellationToken cancellationToken) => Task.FromResult(false);

    public Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken) =>
        Task.FromResult<IReadOnlyList<ScreenWindow>>([new ScreenWindow(Window, App, "Sample inbox", AppId)]);

    public Task<string?> Focused(CancellationToken cancellationToken) => Task.FromResult<string?>(null);

    public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) =>
        throw new NotSupportedException("The sample screen takes no pictures.");

    public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken) => Task.FromResult(ScreenField.Open);

    public Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken)
    {
        Clicks++;
        return Task.FromResult(ScreenAct.Done);
    }

    public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken) =>
        Task.FromResult(ScreenAct.Done);

    public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken) =>
        Task.FromResult(ScreenAct.Done);

    public Task<ScreenAct> Scroll(string window, ScreenTarget target, bool up, int clicks, bool foreground, CancellationToken cancellationToken) =>
        Task.FromResult(ScreenAct.Done);

    public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

    public void Dispose() => Disposed = true;

    #endregion
}
