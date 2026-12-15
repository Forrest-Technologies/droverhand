namespace Drover.Native.Controls;

/// <summary>
/// A horizontal drag on a transient surface. A toast can also go up and a sheet can go down.
/// Listen on the grip only, leaving text selection, buttons and scrolling in the body alone.
/// </summary>
internal sealed class SwipeDismiss
{
    #region Private Fields

    private readonly FrameworkElement grip;

    private readonly Action dismiss;

    private readonly TranslateTransform offset = new();

    private readonly bool up;

    private readonly bool down;

    private uint? pointer;

    private Point start;

    private Action? stop;

    #endregion

    #region Constructors

    public SwipeDismiss(FrameworkElement grip, FrameworkElement surface, Action dismiss, bool up = false, bool down = false)
    {
        this.grip = grip;
        this.dismiss = dismiss;
        this.up = up;
        this.down = down;
        surface.RenderTransform = offset;
        // Menu items handle their own presses. Observe those too, without stealing a tap from a button.
        grip.AddHandler(UIElement.PointerPressedEvent, new PointerEventHandler(Pressed), true);
        grip.AddHandler(UIElement.PointerMovedEvent, new PointerEventHandler(Moved), true);
        grip.AddHandler(UIElement.PointerReleasedEvent, new PointerEventHandler(Released), true);
        grip.AddHandler(UIElement.PointerCanceledEvent, new PointerEventHandler(Canceled), true);
        grip.PointerCaptureLost += (_, args) =>
        {
            // A menu item can release capture before the release bubbles to the list.
            var id = args.Pointer.PointerId;
            if (pointer == id)
            {
                grip.DispatcherQueue.TryEnqueue(() =>
                {
                    if (pointer == id)
                    {
                        Reset();
                    }
                });
            }
        };
        grip.Unloaded += (_, _) => Reset();
    }

    #endregion

    #region Properties

    /// <summary>A menu must ignore a click generated on release of a drag.</summary>
    public bool Dragging { get; private set; }

    #endregion

    #region Public Methods

    internal static bool Reached(double x, double y, double width, bool up, bool down)
    {
        var distance = Math.Clamp(width / 4, Tokens.Number("DvSpace7"), 2 * Targets.Minimum);
        return Math.Abs(x) >= distance && Math.Abs(x) > 1.5 * Math.Abs(y)
            || (up && y <= -distance || down && y >= distance) && Math.Abs(y) > 1.5 * Math.Abs(x);
    }

    #endregion

    #region Private Methods

    private void Pressed(object sender, PointerRoutedEventArgs args)
    {
        var point = args.GetCurrentPoint(null);
        if (pointer is not null || !point.Properties.IsLeftButtonPressed)
        {
            return;
        }

        var menuItem = false;
        for (var node = args.OriginalSource as DependencyObject; node is not null && node != grip; node = VisualTreeHelper.GetParent(node))
        {
            if (node is MenuItem)
            {
                menuItem = true;
                break;
            }

            if (node is ButtonBase or TextBox or PasswordBox or ScrollViewer)
            {
                return;
            }
        }

        Reset();
        if (menuItem || grip.CapturePointer(args.Pointer))
        {
            pointer = args.Pointer.PointerId;
            start = point.Position;
        }
    }

    private void Moved(object sender, PointerRoutedEventArgs args)
    {
        if (pointer != args.Pointer.PointerId)
        {
            return;
        }

        var point = args.GetCurrentPoint(null).Position;
        var x = point.X - start.X;
        var y = point.Y - start.Y;
        if (!Dragging && Math.Max(Math.Abs(x), Math.Abs(y)) < Tokens.Number("DvSpace2"))
        {
            return;
        }

        Dragging = true;
        if (!Motion.IsReduced)
        {
            var horizontal = Math.Abs(x) > 1.5 * Math.Abs(y);
            offset.X = horizontal ? x : 0;
            offset.Y = !horizontal && (up && y < 0 || down && y > 0) ? y : 0;
        }
    }

    private void Released(object sender, PointerRoutedEventArgs args)
    {
        if (pointer != args.Pointer.PointerId)
        {
            return;
        }

        pointer = null;
        var point = args.GetCurrentPoint(null).Position;
        var close = Reached(point.X - start.X, point.Y - start.Y, grip.ActualWidth, up, down);
        grip.ReleasePointerCapture(args.Pointer);
        if (close)
        {
            Reset();
            dismiss();
            return;
        }

        Dragging = false;
        var x = offset.X;
        var y = offset.Y;
        if (x != 0 || y != 0)
        {
            stop = Motion.Ease("DvDur1", part =>
            {
                offset.X = x * (1 - part);
                offset.Y = y * (1 - part);
            }, Rest);
        }
    }

    private void Canceled(object sender, PointerRoutedEventArgs args)
    {
        if (pointer == args.Pointer.PointerId)
        {
            Reset();
        }
    }

    private void Reset()
    {
        pointer = null;
        Dragging = false;
        stop?.Invoke();
        Rest();
    }

    private void Rest()
    {
        stop = null;
        offset.X = offset.Y = 0;
    }

    #endregion
}
