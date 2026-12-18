namespace Drover.Native.Bots;

/// <summary>
/// A connector shared by the conversation's crew and the bot editor's list. Each child is a row followed
/// by its own branch. The line stops at the last child's row, clear of that bot's descendants.
/// </summary>
internal sealed class CrewBranch : Panel
{
    #region Private Fields

    private readonly StackPanel group;

    private readonly List<(StackPanel Item, Border Arm)> branches = [];

    private readonly Border stem = new() { IsHitTestVisible = false };

    #endregion

    #region Constructors

    public CrewBranch(IEnumerable<StackPanel> items, string? name = null)
    {
        group = name is null
            ? new StackPanel { Spacing = Tokens.Number("DvSpace1") }
            : new NamedGroup(name, "DvSpace2") { Role = AutomationControlType.List };
        group.Padding = new(0, group.Spacing, 0, 0);
        Children.Add(group);
        Children.Add(stem);
        foreach (var item in items)
        {
            var arm = new Border { IsHitTestVisible = false };
            group.Children.Add(item);
            Children.Add(arm);
            branches.Add((item, arm));
        }

        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Overrides

    protected override Size MeasureOverride(Size availableSize)
    {
        var indent = Indent(availableSize.Width);
        group.Measure(new(availableSize.Width - indent, availableSize.Height));
        foreach (var line in Children.OfType<Border>())
        {
            line.Measure(availableSize);
        }

        return new(group.DesiredSize.Width + indent, group.DesiredSize.Height);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        var indent = Indent(finalSize.Width);
        group.Arrange(new(indent, 0, finalSize.Width - indent, finalSize.Height));
        var stroke = Tokens.Number("DvBorder");
        var start = Math.Max(0, indent - Tokens.Number("DvSpace2") - stroke);
        var y = group.Padding.Top;
        var center = 0d;
        foreach (var (item, arm) in branches)
        {
            center = Math.Round(y + item.Children[0].DesiredSize.Height / 2);
            arm.Arrange(new(start, center, indent - start, stroke));
            y += item.DesiredSize.Height + group.Spacing;
        }

        stem.Arrange(new(start, 0, Math.Min(stroke, indent), center));
        return finalSize;
    }

    #endregion

    #region Private Methods

    // Share the remaining space with deeper levels. Even a long chain leaves a column for the bot and its actions.
    private double Indent(double width)
    {
        // The chat rail has no trailing Add button, so even its narrowest setting keeps a visible tree.
        var spare = width - Tokens.Number("DvColumnMin");
        if (group is not NamedGroup)
        {
            spare += Targets.Minimum + Tokens.Number("DvSpace2");
        }
        else
        {
            // In Crew the portrait and trailing actions must leave room to distinguish similar names.
            spare -= Tokens.Number("DvAvatar48");
        }

        return Math.Clamp(Math.Floor(spare / 3), 0, Tokens.Number("DvSpace6"));
    }

    private void Paint()
    {
        foreach (var line in Children.OfType<Border>())
        {
            line.Background = Tokens.Brush(this, "DvLine");
        }
    }

    #endregion
}
