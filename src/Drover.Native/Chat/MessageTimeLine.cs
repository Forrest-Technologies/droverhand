namespace Drover.Native.Chat;

/// <summary>Keeps actions and time at the trailing edge, below the text when they would crowd it.</summary>
internal sealed class MessageTimeLine : Panel
{
    #region Private Fields

    // Keep the row chosen in Measure. Rounding its desired width during Arrange must not create an extra row
    // after the bubble has already reserved its height.
    private bool inline;

    private double rowGap;

    #endregion

    #region Properties

    /// <summary>With an optional usage caption the tail always belongs below the message.</summary>
    internal bool Below { get; set; }

    #endregion

    #region Overrides

    protected override Size MeasureOverride(Size availableSize)
    {
        if (Children.Count == 1)
        {
            Children[0].Measure(availableSize);
            return Children[0].DesiredSize;
        }

        if (Children.Count != 2)
        {
            return new(0, 0);
        }

        var room = new Size(availableSize.Width, double.PositiveInfinity);
        Children[0].Measure(room);
        Children[1].Measure(room);
        var text = Children[0].DesiredSize;
        var tail = Children[1].DesiredSize;
        var gap = text.Width > 0 && tail.Width > 0 ? Tokens.Number("DvSpace2") : 0;
        var together = text.Width + gap + tail.Width;
        // Keep a brief answer on its own line unless the words occupy at least two thirds of the row.
        inline = !Below && 2 * (gap + tail.Width) <= text.Width && together <= room.Width && text.Height <= tail.Height;
        // A selectable line can extend a little past its line height in the browser accessibility tree.
        rowGap = !inline && text.Height > 0 && tail.Height > 0 ? Tokens.Number("DvSpace1") : 0;
        return inline
            ? new(together, Math.Max(text.Height, tail.Height))
            : new(Math.Max(text.Width, tail.Width), text.Height + rowGap + tail.Height);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        if (Children.Count == 1)
        {
            Children[0].Arrange(new(0, 0, finalSize.Width, finalSize.Height));
            return finalSize;
        }

        if (Children.Count != 2)
        {
            return finalSize;
        }

        var text = Children[0].DesiredSize;
        var tail = Children[1].DesiredSize;
        var textTop = inline ? Math.Max(0, (tail.Height - text.Height) / 2) : 0;
        var tailTop = inline ? Math.Max(0, (text.Height - tail.Height) / 2) : text.Height + rowGap;
        // A caption starts under the reply text. The actions stay together at the trailing edge.
        var tailLeft = Below ? 0 : Math.Max(0, finalSize.Width - tail.Width);
        Children[0].Arrange(new(0, textTop, Math.Min(finalSize.Width, text.Width), text.Height));
        Children[1].Arrange(new(tailLeft, tailTop, finalSize.Width - tailLeft, tail.Height));
        return finalSize;
    }

    #endregion
}
