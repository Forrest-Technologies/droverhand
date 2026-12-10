namespace Drover.Native.Controls;

/// <summary>
/// What opens and closes under a line: a row's detail, a section's body. It takes the height of what it holds times
/// how far open it is, and clips the rest, so opening and closing ease over one short duration and whatever is under
/// it moves with it. What it holds is measured at its full height throughout, so text that arrives while it moves
/// never makes it jump. With reduced motion, or before it is on the screen, it is simply open or closed.
/// </summary>
internal sealed class Fold : Panel
{
    #region Private Fields

    // Stops the move under way, when there is one.
    private Action? stop;

    // How far open: 0 is closed, 1 is open.
    private double shown;

    private bool Moving => stop is not null;

    #endregion

    #region Constructors

    public Fold()
    {
        Visibility = Visibility.Collapsed;
        Unloaded += (_, _) => Rest();
    }

    #endregion

    #region Properties

    /// <summary>Raised once nothing of what it holds shows any more: at once for a close that does not move.</summary>
    public event Action? Closed;

    /// <summary>True from the moment it is told to open until the moment it is told to close.</summary>
    public bool IsOpen { get; private set; }

    /// <summary>What it holds.</summary>
    public UIElement? Child
    {
        get => Children.Count > 0 ? Children[0] : null;
        set
        {
            Children.Clear();
            if (value is not null)
            {
                Children.Add(value);
            }
        }
    }

    #endregion

    #region Public Methods

    /// <summary>Opens or closes it. <paramref name="eased"/> is false for a change the person did not just ask for.</summary>
    public void Show(bool open, bool eased = true)
    {
        if (open == IsOpen)
        {
            return;
        }

        IsOpen = open;
        if (!eased || !IsLoaded || Motion.Duration("DvDur2") == TimeSpan.Zero)
        {
            Rest();
            return;
        }

        var from = shown;
        stop?.Invoke();
        stop = null;
        Visibility = Visibility.Visible;
        stop = Motion.Ease(
            "DvDur2",
            eased =>
            {
                shown = from + (((IsOpen ? 1 : 0) - from) * eased);
                Opacity = shown;
                InvalidateMeasure();
            },
            Rest);
    }

    #endregion

    #region Layout

    protected override Size MeasureOverride(Size availableSize)
    {
        if (Child is not { } child)
        {
            return new(0, 0);
        }

        child.Measure(new(availableSize.Width, double.PositiveInfinity));
        return new(child.DesiredSize.Width, child.DesiredSize.Height * shown);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        if (Child is { } child)
        {
            child.Arrange(new(0, 0, finalSize.Width, child.DesiredSize.Height));
        }

        // Only while it moves: at rest it is as tall as what it holds, and a clip would cut a focus ring at its edge.
        Clip = Moving ? new RectangleGeometry { Rect = new(0, 0, finalSize.Width, finalSize.Height) } : null;
        return finalSize;
    }

    #endregion

    #region Private Methods

    // Open or closed, with nothing moving.
    private void Rest()
    {
        stop?.Invoke();
        stop = null;
        shown = IsOpen ? 1 : 0;
        Opacity = 1;
        Visibility = IsOpen ? Visibility.Visible : Visibility.Collapsed;
        InvalidateMeasure();
        InvalidateArrange();
        if (!IsOpen)
        {
            Closed?.Invoke();
        }
    }

    #endregion
}
