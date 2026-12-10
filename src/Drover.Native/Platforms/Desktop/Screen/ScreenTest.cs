namespace Drover.Native.Platform;

/// <summary>
/// The small window the app opens for the self-test: its title, by which the screen finds it among the open windows,
/// the words on its one button, and a task that ends when the button was pressed. Letting go of it closes the window.
/// </summary>
internal interface IScreenTestWindow : IAsyncDisposable
{
    string Title { get; }

    string ButtonWords { get; }

    Task Clicked { get; }
}


/// <summary>
/// The self-test at the end of the check panel: the app opens a small window of its own, and the screen is asked to
/// find it, read it and click its button, the way a bot's job would. It runs against the <see cref="IScreen"/>
/// directly, because the connector's screen jobs never let a bot into the app's own windows, and it sends nothing
/// anywhere: the picture and the tree are read here and dropped
/// (docs/architecture/22-your-own-computer.md, "Asked when needed").
/// </summary>
internal static partial class ScreenTest
{
    #region Constants

    /// <summary>The longest the whole test may take before it is said to have failed.</summary>
    public static readonly TimeSpan Limit = TimeSpan.FromSeconds(20);

    /// <summary>How often the open windows are listed again while the test window is not among them yet.</summary>
    public static readonly TimeSpan ListEvery = TimeSpan.FromSeconds(0.25);

    #endregion

    #region Public Methods

    /// <summary>
    /// True when the screen found the window, read it and its click reached the button. False when it did not within
    /// <see cref="Limit"/>. The button is named by its element where the window's tree lists it; where the tree does
    /// not, the button fills the window, and the middle of the window's picture is clicked.
    /// </summary>
    public static async Task<bool> Run(
        IScreen screen,
        Func<Task<IScreenTestWindow>> open,
        TimeProvider time,
        ILogger logger,
        CancellationToken cancellationToken,
        TimeSpan? within = null)
    {
        await using var window = await open();
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        limit.CancelAfter(within ?? Limit);

        try
        {
            var listed = await Find(screen, window.Title, time, limit.Token);
            var look = await screen.Capture(listed.Id, limit.Token);
            var target = Element(look.Tree, window.ButtonWords) is { } element
                ? new ScreenTarget(element, null, null)
                : new ScreenTarget(null, look.Width / 2, look.Height / 2);

            if (await screen.Click(listed.Id, target, ScreenButton.Left, false, false, limit.Token) is ScreenAct.NotInBackground)
            {
                // The window is the app's own and the person just asked for the test, so it may come forward.
                await screen.Click(listed.Id, target, ScreenButton.Left, false, true, limit.Token);
            }

            await window.Clicked.WaitAsync(limit.Token);
            return true;
        }
        catch (OperationCanceledException exception) when (!cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("The screen's self-test did not finish in time ({Kind}).", exception.GetType().Name);
            return false;
        }
        catch (ConnectorRefusedException exception)
        {
            // What the driver said could quote the screen, so the log gets the kind of failure and no more.
            logger.LogWarning("The screen's self-test was refused ({Kind}).", exception.GetType().Name);
            return false;
        }
    }

    /// <summary>
    /// The element a tree names for a button with these words: the number in the brackets of the first line that
    /// holds the words. Null when no line does.
    /// </summary>
    public static string? Element(string? tree, string words) =>
        tree?.Split('\n').Where(line => line.Contains(words, StringComparison.Ordinal))
            .Select(line => ElementNumber().Match(line))
            .Where(match => match.Success)
            .Select(match => match.Groups[1].Value)
            .FirstOrDefault();

    #endregion

    #region Private Methods

    private static async Task<ScreenWindow> Find(IScreen screen, string title, TimeProvider time, CancellationToken cancellationToken)
    {
        while (true)
        {
            var windows = await screen.Windows(cancellationToken);

            if (windows.FirstOrDefault(window => string.Equals(window.Title, title, StringComparison.Ordinal)) is { } found)
            {
                return found;
            }

            await Task.Delay(ListEvery, time, cancellationToken);
        }
    }

    [GeneratedRegex(@"\[(\d{1,9})\]")]
    private static partial Regex ElementNumber();

    #endregion
}
