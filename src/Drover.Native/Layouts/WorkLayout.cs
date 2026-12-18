namespace Drover.Native.Layouts;

/// <summary>
/// A scrolling work page with shared navigation.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Body))]
public sealed class WorkLayout : Grid
{
    #region Private Fields

    private readonly StackPanel body = new();

    private readonly PhoneNav dock;

    private readonly ScrollViewer scroller = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        IsTabStop = false,
    };

    private readonly Navigator navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();

    #endregion

    #region Constructors

    public WorkLayout()
    {
        body.MaxWidth = Tokens.Number("DvWorkWidth");
        var main = new Grid();
        main.Children.Add(new Yard());
        scroller.Content = body;
        main.Children.Add(scroller);
        AutomationProperties.SetLandmarkType(main, AutomationLandmarkType.Main);

        dock = new(main);
        Children.Add(new SessionGate { Body = dock });
        Loaded += (_, _) => Watch();
        Unloaded += (_, _) => navigator.Navigated -= ShowWhere;
    }

    #endregion

    #region Properties

    /// <summary>What the screen holds, stacked in the column.</summary>
    public UIElementCollection Body => body.Children;

    public ScrollViewer Scroller => scroller;

    #endregion

    #region Overrides

    protected override Size MeasureOverride(Size availableSize)
    {
        var wide = PhoneNav.FitsBeside(availableSize.Width, availableSize.Height);
        dock.Fit(wide);
        var side = Tokens.Number(wide ? "DvSpace4" : "DvSpace3");
        var gap = Tokens.Number(wide ? "DvSpace4" : "DvSpace2");
        body.Padding = new(side, gap, side, Tokens.Number("DvSpace5"));
        body.Spacing = gap;
        return base.MeasureOverride(availableSize);
    }

    #endregion

    #region Private Methods

    private void Watch()
    {
        navigator.Navigated -= ShowWhere;
        navigator.Navigated += ShowWhere;
        ShowWhere(navigator.Current, NavigationKind.Replace);
    }

    private void ShowWhere(string address, NavigationKind kind) => dock.ShowWhere(address);

    #endregion
}
