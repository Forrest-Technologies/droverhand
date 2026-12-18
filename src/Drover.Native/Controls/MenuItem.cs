namespace Drover.Native.Controls;

/// <summary>One action of a <see cref="Menu"/>. Choosing it closes the menu, puts the focus back on the menu's button, and then acts.</summary>
public sealed class MenuItem : PlainButton
{
    #region Constructors

    public MenuItem()
    {
        RingInside = true;
        HorizontalAlignment = HorizontalAlignment.Stretch;
        HorizontalContentAlignment = HorizontalAlignment.Stretch;
        Padding = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), 0);
    }

    #endregion

    #region Properties

    /// <summary>Raised when the item is chosen, after the menu has closed.</summary>
    public event EventHandler? Selected;

    /// <summary>Waits for the menu to finish closing before another flyout takes focus.</summary>
    internal bool OpensFlyout { get; init; }

    #endregion

    #region Public Methods

    /// <summary>
    /// An item with a mark before its words, so a list of actions can be told apart at a glance. An action that
    /// removes something is in the color of danger, and its words still say what it removes.
    /// </summary>
    public static MenuItem Marked(IconName icon, string label, bool removes = false, bool opensFlyout = false, string? detail = null)
    {
        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        var words = new TextBlock
        {
            Text = label,
            TextWrapping = TextWrapping.Wrap,
            VerticalAlignment = VerticalAlignment.Center,
        };
        content.Children.Add(new Icon { NameOfIcon = icon, VerticalAlignment = VerticalAlignment.Center });
        var item = new MenuItem { Content = content, OpensFlyout = opensFlyout };
        if (detail is null)
        {
            Grid.SetColumn(words, 1);
            content.Children.Add(words);
        }
        else
        {
            var labels = new StackPanel
            {
                Margin = new(0, Tokens.Number("DvSpace2"), 0, Tokens.Number("DvSpace2")),
                Children = { words, Styles.Text(detail, "DvTextCaption") },
            };
            Grid.SetColumn(labels, 1);
            content.Children.Add(labels);
            AutomationProperties.SetHelpText(item, detail);
        }

        if (removes)
        {
            (item.Ink, item.HoverInk) = ("DvDanger", "DvDanger");
        }

        AutomationProperties.SetName(item, label);
        return item;
    }

    #endregion

    #region Private Methods

    internal void RaiseSelected() => Selected?.Invoke(this, EventArgs.Empty);

    protected override AutomationPeer OnCreateAutomationPeer() => new RoleButtonPeer(this, AutomationControlType.MenuItem);

    #endregion
}
