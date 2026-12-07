namespace Drover.Native.Pages;

/// <summary>
/// The rules every bot in the space follows. Its job: let an owner or admin write a rule once for every bot, lock the
/// ones no bot may be let off, and see how many bots each is off for. The list, starters and form are the bot editor's
/// Rules section, shown for the space.
/// </summary>
public sealed class RulesPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly RulesViewModel model = Make<RulesViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly TextBlock memberNote = Styles.Text(RulesViewModel.MemberNote, "DvTextSecondary");

    private readonly TextBlock noRules = Styles.Text(RulesViewModel.NoRules, "DvTextSecondary");

    private readonly RulesPanel panel;

    private string? noticeShown;

    #endregion

    #region Constructors

    public RulesPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = RulesViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(RulesViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);

        memberNote.TextWrapping = noRules.TextWrapping = TextWrapping.Wrap;
        panel = new RulesPanel(model.Part, model.Notify);
        ready.Children.Add(memberNote);
        ready.Children.Add(noRules);
        ready.Children.Add(panel);

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Rules · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private void Refresh()
    {
        ShowNotice();
        ready.Shown(model.State is ProjectScreenState.Ready);
        if (model.State is not ProjectScreenState.Ready)
        {
            return;
        }

        memberNote.Shown(!model.CanManage);
        noRules.Shown(model.NoRulesShown);
        panel.Shown(model.CanManage);
        if (model.CanManage)
        {
            panel.Show();
        }
    }

    // The state that takes the screen's place is made once for each state, so its button keeps the focus.
    private void ShowNotice()
    {
        var state = model.State switch
        {
            ProjectScreenState.Loading => "loading",
            ProjectScreenState.Failed => $"failed:{model.LoadProblem}",
            _ => null,
        };

        if (state == noticeShown)
        {
            return;
        }

        noticeShown = state;
        notice.Shown(state is not null);
        notice.Content = state switch
        {
            null => null,
            "loading" => PageParts.Waiting(RulesViewModel.Loading),
            _ => Failed(),
        };
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = RulesViewModel.LoadFailedTitle,
            Cause = model.LoadProblem ?? string.Empty,
            ActionLabel = RulesViewModel.TryAgain,
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    #endregion
}
