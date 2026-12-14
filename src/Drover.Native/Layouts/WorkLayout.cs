namespace Drover.Native.Layouts;

/// <summary>
/// A workspace page with one scrolling column. Wide windows put navigation in the top bar. The dock takes
/// over when that bar would crowd the account name, leaving the top of the screen to the page's own heading.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Body))]
public sealed class WorkLayout : Grid
{
    #region Private Fields

    private readonly Border header = new() { Visibility = Visibility.Collapsed };

    private double barWidth;

    private double workspaceWidth;

    private readonly StackPanel nav = new() { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace1") };

    private readonly AccountMenu account = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly StackPanel body = new();

    private readonly PhoneNav dock = new() { Visibility = Visibility.Collapsed };

    private readonly ScrollViewer scroller = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        IsTabStop = false,
    };

    private readonly NavLink[] links =
    [
        new("Conversations", Addresses.Home, matchesWhole: true),
        new("Projects", Addresses.Projects),
        new("Bots", Addresses.Bots),
        new("Models", Addresses.Models),
        new("Tools", Addresses.Tools),
        new("Extensions", Addresses.Extensions),
    ];

    private readonly Navigator navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();

    #endregion

    #region Constructors

    public WorkLayout()
    {
        var page = new Grid();
        page.RowDefinitions.Add(new() { Height = GridLength.Auto });
        page.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        page.RowDefinitions.Add(new() { Height = GridLength.Auto });

        AutomationProperties.SetName(nav, "DroverHand");
        AutomationProperties.SetLandmarkType(nav, AutomationLandmarkType.Navigation);
        foreach (var link in links)
        {
            nav.Children.Add(link);
        }

        var bar = new Grid { ColumnSpacing = Tokens.Number("DvSpace4") };
        bar.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        bar.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        bar.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        account.HorizontalAlignment = HorizontalAlignment.Right;
        SetColumn(nav, 1);
        SetColumn(account, 2);
        var home = Home();
        bar.Children.Add(home);
        bar.Children.Add(nav);
        bar.Children.Add(account);
        header.Child = bar;
        header.Padding = Tokens.Space("DvSpace4", "DvSpace1");
        header.BorderThickness = new(0, 0, 0, Tokens.Number("DvBorder"));

        body.MaxWidth = Tokens.Number("DvWorkWidth");
        var main = new Grid();
        main.Children.Add(new Yard());
        scroller.Content = body;
        main.Children.Add(scroller);
        AutomationProperties.SetLandmarkType(main, AutomationLandmarkType.Main);

        SetRow(main, 1);
        SetRow(dock, 2);
        page.Children.Add(header);
        page.Children.Add(main);
        page.Children.Add(dock);

        var gate = new SessionGate();
        gate.Body = page;
        Children.Add(gate);

        // Keep room for the account name before the six links compete with it.
        void MeasureBar()
        {
            if (nav.ActualWidth > 0 && home.ActualWidth > 0)
            {
                barWidth = home.ActualWidth + nav.ActualWidth + 2 * bar.ColumnSpacing
                    + header.Padding.Left + header.Padding.Right + Tokens.Number("DvEntryWidth") / 3;
                Fit();
            }
        }

        nav.SizeChanged += (_, _) => MeasureBar();
        home.SizeChanged += (_, _) => MeasureBar();
        Loaded += (_, _) => Watch();
        Unloaded += (_, _) => navigator.Navigated -= ShowWhere;
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    /// <summary>What the screen holds, stacked in the column.</summary>
    public UIElementCollection Body => body.Children;

    public ScrollViewer Scroller => scroller;

    #endregion

    #region Overrides

    // Pick the navigation before arranging the first focusable control. Hiding a temporary top bar
    // after layout moves the page up but can leave the keyboard ring at the old position.
    protected override Size MeasureOverride(Size availableSize)
    {
        if (availableSize.Width > 0 && availableSize.Width != workspaceWidth)
        {
            workspaceWidth = availableSize.Width;
            Fit();
        }

        return base.MeasureOverride(availableSize);
    }

    #endregion

    #region Private Methods

    private PlainButton Home()
    {
        var word = Styles.Text("DroverHand", "DvTextH3");
        word.CharacterSpacing = (int)Tokens.Dictionary["DvTracking"];
        word.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetHeadingLevel(word, AutomationHeadingLevel.None);
        var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        content.Children.Add(new DroverMark { VerticalAlignment = VerticalAlignment.Center });
        content.Children.Add(word);

        var home = new PlainButton { Content = content, HoverFill = null, Padding = new(0) };
        AutomationProperties.SetName(home, "DroverHand");
        home.Click += (_, _) => navigator.NavigateTo(Addresses.Home);
        return home;
    }

    private void Watch()
    {
        navigator.Navigated -= ShowWhere;
        navigator.Navigated += ShowWhere;
        ShowWhere(navigator.Current, NavigationKind.Replace);
    }

    private void ShowWhere(string address, NavigationKind kind)
    {
        foreach (var link in links)
        {
            link.ShowWhere(address);
        }

        dock.ShowWhere(address);
    }

    private void Fit()
    {
        var useDock = workspaceWidth < Math.Max(barWidth, (double)Styles.Dictionary["DvBreakCrew"]);
        var side = Tokens.Number(useDock ? "DvSpace3" : "DvSpace4");
        var gap = Tokens.Number(useDock ? "DvSpace2" : "DvSpace4");
        body.Padding = new(side, gap, side, Tokens.Number("DvSpace5"));
        body.Spacing = gap;
        if (!useDock && barWidth > 0 && double.IsFinite(workspaceWidth))
        {
            account.FitLabel(workspaceWidth - barWidth + Tokens.Number("DvEntryWidth") / 3);
        }

        header.Visibility = useDock ? Visibility.Collapsed : Visibility.Visible;
        dock.Visibility = useDock ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Paint()
    {
        header.Background = Tokens.Brush(this, "DvBg1");
        header.BorderBrush = Tokens.Brush(this, "DvLine");
    }

    #endregion
}
