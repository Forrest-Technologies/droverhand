namespace Drover.Native.Chat;

/// <summary>
/// The sources a reply cites, under its words: each a row with the source's title and, under it, the site it opens.
/// A source opens outside the app. Its title came from the model's provider and is shown as plain text.
/// </summary>
public sealed class ReplySources : StackPanel
{
    #region Private Fields

    private readonly TextBlock heading = Styles.Text("Sources", "DvTextCaption");

    private readonly StackPanel links = new();

    private IReadOnlyList<SourceLink> shown = [];

    #endregion

    #region Constructors

    public ReplySources()
    {
        Spacing = Tokens.Number("DvSpace1");
        AutomationProperties.SetAccessibilityView(heading, AccessibilityView.Raw);
        AutomationProperties.SetName(this, "Sources");
        Children.Add(heading);
        Children.Add(links);
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    public IReadOnlyList<SourceLink> Sources
    {
        get => shown;
        set
        {
            if (shown.SequenceEqual(value))
            {
                return;
            }

            shown = value;
            Draw();
        }
    }

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Group);

    private void Draw()
    {
        links.Children.Clear();

        foreach (var source in shown)
        {
            links.Children.Add(Row(source));
        }

        Paint();
    }

    // One source is one row and one target: its title over the site it opens, so the two read as a pair and a long
    // title never pushes its site onto a line where it looks like the heading of the next source. The row is quiet at
    // rest. A source is found by its place in the list, so its words need no accent and no underline.
    private static Link Row(SourceLink source)
    {
        var title = Styles.Text(source.Title, "DvTextLabel");
        title.TextWrapping = TextWrapping.NoWrap;
        title.TextTrimming = TextTrimming.CharacterEllipsis;
        AutomationProperties.SetAccessibilityView(title, AccessibilityView.Raw);

        var site = Styles.Text(source.Site, "DvTextCaption");
        site.TextWrapping = TextWrapping.NoWrap;
        site.TextTrimming = TextTrimming.CharacterEllipsis;
        AutomationProperties.SetAccessibilityView(site, AccessibilityView.Raw);

        // A source without a title is named by its site already, so the site is not said twice.
        var words = new StackPanel();
        words.Children.Add(title);
        if (source.Title != source.Site)
        {
            words.Children.Add(site);
        }

        var link = new Link
        {
            Address = source.Address,
            Ink = "DvText",
            HoverInk = "DvText",
            HoverFill = "DvBg3",
            Radius = "DvRadiusControl",
            RingInside = true,
            MinHeight = Targets.Minimum,
            Padding = Tokens.Space("DvSpace2", "DvSpace1"),
            HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Left,
            VerticalContentAlignment = VerticalAlignment.Center,
            Content = words,
        };
        AutomationProperties.SetName(link, ChatRows.SourceName(source));

        return link;
    }

    private void Paint()
    {
        heading.Foreground = Tokens.Brush(this, "DvText3");

        foreach (var words in links.Children.OfType<Link>().Select(link => link.Content).OfType<StackPanel>())
        {
            words.Children.OfType<TextBlock>().First().Foreground = Tokens.Brush(this, "DvText");
            foreach (var site in words.Children.OfType<TextBlock>().Skip(1))
            {
                site.Foreground = Tokens.Brush(this, "DvText3");
            }
        }
    }

    #endregion
}
