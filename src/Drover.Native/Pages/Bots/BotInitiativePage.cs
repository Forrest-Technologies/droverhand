namespace Drover.Native.Pages;

/// <summary>The person's initiative settings and game plan for one bot.</summary>
public sealed class BotInitiativePage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly BotInitiativePageViewModel model = Make<BotInitiativePageViewModel>();

    private readonly ScreenHeader header = new() { BackLabel = "Back to conversation" };

    private readonly ContentPresenter body = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch };

    private readonly InitiativeRail initiative = new();

    private string? shownTitle;

    #endregion

    #region Constructors

    public BotInitiativePage()
    {
        initiative.UseScroll(layout.Scroller);
        layout.Body.Add(header);
        layout.Body.Add(body);
        model.PropertyChanged += (_, _) => Refresh();
        Loaded += (_, _) => ShowTitle();
        Content = layout;
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => model.Title;

    #endregion

    #region Overrides

    protected override async Task Opened(RouteMatch<Type> route)
    {
        if (route.GuidParameter("BotId") is { } botId)
        {
            await model.Open(botId);
        }
    }

    #endregion

    #region Private Methods

    private void Refresh()
    {
        header.Title = model.Heading;
        header.BackLabel = model.Bot is null ? "Back to bots" : "Back to conversation";
        header.BackAddress = model.BackAddress;
        body.Content = model.State switch
        {
            BotInitiativePageState.Ready => Ready(),
            BotInitiativePageState.Failed => Failed(),
            BotInitiativePageState.Missing => new EmptyState
            {
                Title = "Bot not found",
                Cause = "It was removed, or it belongs to another space.",
                ActionLabel = "Back to bots",
                ActionHref = Addresses.Bots,
            },
            _ => PageParts.Waiting("Loading initiative."),
        };
        ShowTitle();
    }

    private void ShowTitle()
    {
        if (shownTitle != Title && IsLoaded && ((App)Application.Current).MainWindow is { } window)
        {
            shownTitle = Title;
            PlatformShell.SetTitle(window, Title);
        }
    }

    private InitiativeRail Ready()
    {
        initiative.Bot = model.Bot;
        return initiative;
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = "DroverHand could not load initiative",
            Cause = model.Problem ?? "The server did not answer.",
            ActionLabel = "Try again",
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    #endregion
}
