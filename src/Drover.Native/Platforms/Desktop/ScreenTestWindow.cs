namespace Drover.Native.Platform;

/// <summary>
/// The window the self-test opens: one button that fills it, so a click in its middle reaches the button on a system
/// whose windows list no elements. It is opened and closed on the interface's own thread.
/// </summary>
internal sealed class ScreenTestWindow : IScreenTestWindow
{
    #region Private Fields

    private readonly Microsoft.UI.Dispatching.DispatcherQueue queue;

    private readonly Window window;

    private readonly TaskCompletionSource clicked = new(TaskCreationOptions.RunContinuationsAsynchronously);

    #endregion

    #region Constants

    public const string WindowTitle = "DroverHand screen test";

    public const string Words = "Press to finish the test";

    private const int Side = 320;

    #endregion

    #region Constructors

    private ScreenTestWindow(Microsoft.UI.Dispatching.DispatcherQueue queue, ElementTheme theme)
    {
        this.queue = queue;

        var button = new Button
        {
            Content = Words,
            HorizontalAlignment = HorizontalAlignment.Stretch,
            VerticalAlignment = VerticalAlignment.Stretch,
        };
        AutomationProperties.SetName(button, Words);
        AutomationProperties.SetAutomationId(button, "ScreenTestButton");
        button.Click += (_, _) => clicked.TrySetResult();

        window = new Window { Title = WindowTitle, Content = new Grid { RequestedTheme = theme, Children = { button } } };
        window.AppWindow.Resize(new(Side, Side));
        window.Activate();
    }

    #endregion

    #region Properties

    public string Title => WindowTitle;

    public string ButtonWords => Words;

    public Task Clicked => clicked.Task;

    #endregion

    #region Public Methods

    /// <summary>Opens the window on the interface's thread, in the theme the app is shown in.</summary>
    public static Task<IScreenTestWindow> Open(Window main, ILogger logger)
    {
        var opened = new TaskCompletionSource<IScreenTestWindow>(TaskCreationOptions.RunContinuationsAsynchronously);
        var queue = main.DispatcherQueue;
        var asked = queue.TryEnqueue(() =>
        {
            try
            {
                var theme = (main.Content as FrameworkElement)?.ActualTheme ?? ElementTheme.Default;
                opened.TrySetResult(new ScreenTestWindow(queue, theme));
            }
            catch (Exception exception) when (exception is InvalidOperationException or NotSupportedException or COMException)
            {
                logger.LogWarning("The self-test's window could not be opened ({Kind}).", exception.GetType().Name);
                opened.TrySetException(new ConnectorRefusedException("The test window could not be opened."));
            }
        });

        if (!asked)
        {
            opened.TrySetException(new ConnectorRefusedException("The test window could not be opened."));
        }

        return opened.Task;
    }

    public ValueTask DisposeAsync()
    {
        queue.TryEnqueue(window.Close);
        return ValueTask.CompletedTask;
    }

    #endregion
}
