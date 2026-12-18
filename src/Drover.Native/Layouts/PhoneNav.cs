namespace Drover.Native.Layouts;

/// <summary>One set of destinations beside a wide workspace or below a narrow one.</summary>
public sealed class PhoneNav : Grid
{
    #region Private Fields

    private readonly FrameworkElement workspace;

    private Point workspaceOrigin;

    private readonly Border bar = new();

    private readonly Grid cells = new();

    private readonly AccountMenu account = new() { Compact = true, HorizontalAlignment = HorizontalAlignment.Stretch };

    private (Point Cells, Point Account)? told;

    private bool? beside;

    private readonly NavLink[] links =
    [
        new("Chats", Addresses.Home, IconName.Conversation),
        new("Projects", Addresses.Projects, IconName.Project),
        new("Crew", Addresses.Bots, IconName.Crew),
        new("Connections", null, IconName.Tool),
    ];

    #endregion

    #region Constructors

    public PhoneNav(FrameworkElement workspace)
    {
        this.workspace = workspace;
        ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        SetColumn(workspace, 1);
        AutomationProperties.SetName(cells, "DroverHand");
        AutomationProperties.SetLandmarkType(cells, AutomationLandmarkType.Navigation);
        foreach (var link in links)
        {
            cells.Children.Add(link);
        }

        links[^1].Click += (_, _) => account.OpenConnections();
        cells.Children.Add(account);
        bar.Child = cells;
        Children.Add(bar);
        Children.Add(workspace);
        if (OperatingSystem.IsBrowser())
        {
            LayoutUpdated += (_, _) => TellWhereItStands();
        }

        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    internal static double CellHeight => Math.Max(Targets.Minimum,
        Tokens.Number("DvIcon20") + Tokens.Number("DvLine12") + 3 * Tokens.Number("DvSpace1"));

    internal static double RailWidth => (double)Styles.Dictionary["DvNavWidth"];

    #endregion

    #region Public Methods

    internal static bool FitsBeside(double width, double height) =>
        width >= (double)Styles.Dictionary["DvBreakCrew"] && height >= 5 * CellHeight;

    public void ShowWhere(string current)
    {
        foreach (var link in links)
        {
            link.ShowWhere(current);
        }
    }

    // A phone conversation and its full-screen details return to navigation through Back.
    internal void Fit(bool wide, bool visible = true)
    {
        bar.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
        if (beside == wide)
        {
            return;
        }

        beside = wide;
        SetColumn(bar, wide ? 0 : 1);
        SetRow(bar, wide ? 0 : 1);
        bar.Width = wide ? RailWidth : double.NaN;
        var line = Tokens.Number("DvBorder");
        bar.BorderThickness = wide ? new(0, 0, line, 0) : new(0, line, 0, 0);
        cells.RowDefinitions.Clear();
        cells.ColumnDefinitions.Clear();
        for (var index = 0; index < cells.Children.Count; index++)
        {
            var item = (FrameworkElement)cells.Children[index];
            SetRow(item, wide ? index : 0);
            SetColumn(item, wide ? 0 : index);
            if (wide)
            {
                cells.RowDefinitions.Add(new() { Height = GridLength.Auto });
            }
            else
            {
                // Connections needs more room than the short labels on either side.
                cells.ColumnDefinitions.Add(new() { Width = new(item == links[^1] ? 1.4 : 1, GridUnitType.Star) });
            }
        }
    }

    #endregion

    #region Private Methods

    // The browser's accessibility tree needs new positions when the dock moves without its children resizing.
    private void TellWhereItStands()
    {
        if (!IsLoaded || ActualWidth <= 0)
        {
            return;
        }

        // The workspace moves by the rail width even if its dividers and controls keep their local positions.
        var origin = Corner(workspace);
        if (origin != workspaceOrigin)
        {
            workspaceOrigin = origin;
            SemanticTree.PutBack(workspace);
        }

        if (bar.Visibility is Visibility.Collapsed)
        {
            told = null;
            return;
        }

        var stands = (Corner(cells), Corner(account));
        if (stands == told)
        {
            return;
        }

        told = stands;
        SemanticTree.PutBack(bar);
    }

    // The host already places this page below notifications. Only movement inside it needs a rebuild.
    private Point Corner(UIElement part) => part.TransformToVisual(this).TransformPoint(default);

    private void Paint()
    {
        bar.Background = Tokens.Brush(this, "DvBg1");
        bar.BorderBrush = Tokens.Brush(this, "DvLine");
    }

    #endregion
}
