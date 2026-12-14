namespace Drover.Native.Controls;

/// <summary>
/// Lays its children out in a row and wraps to the next row when the width runs out, with one gap between items
/// and between rows. A child marked <c>FlowPanel.FullRow="True"</c> takes a row of its own.
/// </summary>
public sealed class FlowPanel : Panel
{
    #region Private Fields

    // Preserve line breaks chosen by Measure. Pixel rounding in Arrange can otherwise add a
    // line after the parent has already reserved the height of this group.
    private readonly List<(int First, int End, double Top, double Height)> rows = [];

    #endregion

    #region Properties

    public static readonly DependencyProperty GapProperty = Dp.Register<FlowPanel, double>(nameof(Gap), 0, panel => panel.InvalidateMeasure());

    public static readonly DependencyProperty FullRowProperty =
        DependencyProperty.RegisterAttached("FullRow", typeof(bool), typeof(FlowPanel), new PropertyMetadata(false, (child, _) =>
        {
            if (VisualTreeHelper.GetParent(child) is FlowPanel panel)
            {
                panel.InvalidateMeasure();
            }
        }));

    /// <summary>The space between items and between rows: a spacing token.</summary>
    public double Gap
    {
        get => (double)GetValue(GapProperty);
        set => SetValue(GapProperty, value);
    }

    #endregion

    #region Public Methods

    public static bool GetFullRow(DependencyObject element) => (bool)element.GetValue(FullRowProperty);

    public static void SetFullRow(DependencyObject element, bool value) => element.SetValue(FullRowProperty, value);

    #endregion

    #region Overrides

    protected override Size MeasureOverride(Size availableSize)
    {
        rows.Clear();
        var width = availableSize.Width;
        var (rowWidth, y, rowHeight, widest) = (0d, 0d, 0d, 0d);
        var first = 0;
        var full = false;
        for (var index = 0; index < Children.Count; index++)
        {
            var child = Children[index];
            child.Measure(new(width, double.PositiveInfinity));
            if (child.Visibility is Visibility.Collapsed)
            {
                continue;
            }

            var itemWidth = WidthOf(child, width);
            if (rowHeight > 0 && (full || GetFullRow(child) || rowWidth + Gap + itemWidth > width))
            {
                rows.Add((first, index, y, rowHeight));
                (first, y, rowWidth, rowHeight) = (index, y + rowHeight + Gap, 0, 0);
            }

            full = GetFullRow(child);
            rowWidth += itemWidth + (rowWidth > 0 ? Gap : 0);
            rowHeight = Math.Max(rowHeight, child.DesiredSize.Height);
            widest = Math.Max(widest, rowWidth);
        }

        rows.Add((first, Children.Count, y, rowHeight));
        return new(widest, y + rowHeight);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        foreach (var row in rows)
        {
            ArrangeRow(row.First, row.End, row.Top, row.Height, finalSize.Width);
        }

        return finalSize;
    }

    #endregion

    #region Private Methods

    // A status, a timestamp and an icon can have very different heights. Center each in its own
    // target so a short child never stretches to the height of a wrapped neighbor.
    private void ArrangeRow(int first, int end, double y, double height, double width)
    {
        var x = 0d;
        for (var index = first; index < end; index++)
        {
            var child = Children[index];
            if (child.Visibility is Visibility.Collapsed)
            {
                continue;
            }

            var itemWidth = WidthOf(child, width);
            var itemHeight = child.DesiredSize.Height;
            child.Arrange(new(x, y + ((height - itemHeight) / 2), itemWidth, itemHeight));
            x += itemWidth + Gap;
        }
    }

    private static double WidthOf(UIElement child, double width) =>
        GetFullRow(child) && double.IsFinite(width) ? width : Math.Min(width, child.DesiredSize.Width);

    #endregion
}
