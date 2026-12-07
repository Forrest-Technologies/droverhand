namespace Drover.Native.Chat;

/// <summary>Fits a timestamp beside short messages and below longer messages at their trailing edge.</summary>
internal sealed class MessageTimeLine : Panel
{
    #region Private Methods

    protected override Size MeasureOverride(Size availableSize)
    {
        var width = availableSize.Width;
        foreach (var child in Children)
        {
            child.Measure(new(width, double.PositiveInfinity));
        }

        return Place(width, arrange: false);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        Place(finalSize.Width, arrange: true);
        return finalSize;
    }

    private Size Place(double width, bool arrange)
    {
        if (Children.Count != 2)
        {
            return new(0, 0);
        }

        var text = Children[0].DesiredSize;
        var time = Children[1].DesiredSize;
        var gap = text.Width > 0 && time.Width > 0 ? Tokens.Number("DvSpace2") : 0;
        var inline = text.Width + gap + time.Width <= width;
        var height = inline ? Math.Max(text.Height, time.Height) : text.Height + time.Height;
        if (arrange)
        {
            Children[0].Arrange(new(0, 0, Math.Min(width, text.Width), text.Height));
            Children[1].Arrange(new(Math.Max(0, width - time.Width), height - time.Height,
                Math.Min(width, time.Width), time.Height));
        }

        return new(inline ? text.Width + gap + time.Width : Math.Max(text.Width, time.Width), height);
    }

    #endregion
}
