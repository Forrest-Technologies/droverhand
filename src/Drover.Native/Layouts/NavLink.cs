namespace Drover.Native.Layouts;

/// <summary>A primary destination. Connections opens a chooser, the other destinations have addresses.</summary>
internal sealed class NavLink : PlainButton
{
    #region Private Fields

    private readonly string? address;

    private readonly Icon icon;

    private readonly Border mark = new();

    #endregion

    #region Constructors

    public NavLink(string label, string? address, IconName symbol)
    {
        this.address = address;
        AutomationProperties.SetName(this, label);
        icon = new() { NameOfIcon = symbol, Size = 20, HorizontalAlignment = HorizontalAlignment.Center };
        var column = new StackPanel
        {
            Spacing = Tokens.Number("DvSpace1"),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new(0, Tokens.Number("DvFocusWidth"), 0, Tokens.Number("DvFocusWidth")),
        };
        column.Children.Add(icon);
        column.Children.Add(new TextBlock
        {
            Text = label,
            HorizontalAlignment = HorizontalAlignment.Center,
            TextTrimming = TextTrimming.CharacterEllipsis,
        });
        var cell = new Grid();
        mark.Height = Tokens.Number("DvFocusWidth");
        mark.Width = Tokens.Number("DvSpace6");
        mark.HorizontalAlignment = HorizontalAlignment.Center;
        mark.VerticalAlignment = VerticalAlignment.Top;
        cell.Children.Add(column);
        cell.Children.Add(mark);
        Content = cell;
        (Radius, RingInside) = (null, true);
        MinHeight = PhoneNav.CellHeight;
        Padding = new(0);
        FontSize = Tokens.Number("DvText12");
        HorizontalAlignment = HorizontalAlignment.Stretch;
        VerticalContentAlignment = VerticalAlignment.Stretch;
        if (address is not null)
        {
            Click += (_, _) => Link.Opener?.Invoke(address);
        }
    }

    #endregion

    #region Public Methods

    public void ShowWhere(string current)
    {
        var path = AddressParts.Path(current);
        var here = address switch
        {
            Addresses.Home => path == Addresses.Home,
            null => path is Addresses.Models or Addresses.Tools or Addresses.Computers
                or Addresses.Extensions or Addresses.Git or Addresses.Voice
                || path.StartsWith($"{Addresses.Tools}/", StringComparison.Ordinal)
                || path.StartsWith($"{Addresses.Models}/", StringComparison.Ordinal)
                || path.StartsWith($"{Addresses.Computers}/", StringComparison.Ordinal),
            _ => path == address || path.StartsWith($"{address}/", StringComparison.Ordinal),
        };

        (Ink, HoverInk) = (here ? "DvText" : "DvText2", "DvText");
        Fill = here ? "DvBg3" : null;
        FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[here ? "DvWeightHeading" : "DvWeightLabel"];
        mark.Tag = here;
        AutomationProperties.SetItemStatus(this, here ? "Current page" : string.Empty);
        Repaint();
    }

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() =>
        new RoleButtonPeer(this, address is null ? AutomationControlType.Button : AutomationControlType.Hyperlink);

    protected override void Painted()
    {
        icon.Foreground = CurrentInk;
        mark.Background = mark.Tag is true ? Tokens.Brush(this, "DvText") : null;
    }

    #endregion
}
