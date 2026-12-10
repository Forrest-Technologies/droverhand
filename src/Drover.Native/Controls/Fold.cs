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

    private readonly System.Diagnostics.Stopwatch clock = new();

    // How far open: 0 is closed, 1 is open.
    private double shown;

    private double from;

    private bool moving;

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

        from = shown;
        Visibility = Visibility.Visible;
        clock.Restart();
        if (!moving)
        {
            moving = true;
            CompositionTarget.Rendering += Step;
        }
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
        Clip = moving ? new RectangleGeometry { Rect = new(0, 0, finalSize.Width, finalSize.Height) } : null;
        return finalSize;
    }

    #endregion

    #region Private Methods

    // One frame: the same ease-out the dialogs use, from where it was to where it is going.
    private void Step(object? sender, object e)
    {
        var whole = Motion.Duration("DvDur2").TotalMilliseconds;
        var part = whole <= 0 ? 1 : Math.Min(1, clock.Elapsed.TotalMilliseconds / whole);
        if (part >= 1)
        {
            Rest();
            return;
        }

        var eased = 1 - Math.Pow(1 - part, 3);
        shown = from + (((IsOpen ? 1 : 0) - from) * eased);
        Opacity = shown;
        InvalidateMeasure();
    }

    // Open or closed, with nothing moving.
    private void Rest()
    {
        if (moving)
        {
            moving = false;
            CompositionTarget.Rendering -= Step;
        }

        clock.Reset();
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
