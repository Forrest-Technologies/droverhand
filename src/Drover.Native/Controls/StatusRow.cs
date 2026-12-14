namespace Drover.Native.Controls;

/// <summary>
/// Shows a state beside the item's name and details. If the remaining space is too narrow to identify
/// the item, the state gets its own line. Measures the actual column, including inside a sheet or rail.
/// </summary>
internal sealed class StatusRow : Panel
{
    #region Private Fields

    private readonly double gap = Tokens.Number("DvSpace2");

    private bool stacked;

    #endregion

    #region Constructors

    public StatusRow(UIElement content, UIElement status)
    {
        if (status is Badge badge)
        {
            badge.Wraps = true;
        }

        Children.Add(content);
        Children.Add(status);
    }

    #endregion

    #region Overrides

    protected override Size MeasureOverride(Size availableSize)
    {
        var text = Children[0];
        var state = Children[1];
        state.Measure(availableSize);
        var remaining = availableSize.Width - state.DesiredSize.Width - gap;
        stacked = remaining < (2 * Targets.Minimum) + Tokens.Number("DvSpace6");
        text.Measure(availableSize);
        if (!stacked && text.DesiredSize.Width > remaining)
        {
            var height = text.DesiredSize.Height;
            text.Measure(new(remaining, availableSize.Height));
            // If side-by-side also takes another line, give that line to the state.
            // The name stays readable and the row takes no more room.
            if (text.DesiredSize.Height > height)
            {
                stacked = true;
                text.Measure(availableSize);
            }
        }

        var label = text.DesiredSize;
        var badge = state.DesiredSize;
        return stacked
            ? new(Math.Max(label.Width, badge.Width), label.Height + badge.Height)
            : new(label.Width + gap + badge.Width, Math.Max(label.Height, badge.Height));
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        var text = Children[0];
        var state = Children[1];
        var badge = state.DesiredSize;
        if (stacked)
        {
            text.Arrange(new(0, 0, finalSize.Width, text.DesiredSize.Height));
            state.Arrange(new(0, text.DesiredSize.Height, finalSize.Width, badge.Height));
        }
        else
        {
            var x = finalSize.Width - badge.Width;
            text.Arrange(new(0, 0, Math.Max(0, x - gap), finalSize.Height));
            state.Arrange(new(x, (finalSize.Height - badge.Height) / 2, badge.Width, badge.Height));
        }

        return finalSize;
    }

    #endregion
}
