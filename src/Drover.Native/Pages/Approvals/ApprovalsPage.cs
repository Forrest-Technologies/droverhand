namespace Drover.Native.Pages;

/// <summary>
/// Approvals for every bot. Its job: let an owner or admin choose, once for the space, which calls on a tool set to Ask
/// still need a person. One choice with the sentence that says what it means, the switch that keeps bots from choosing
/// a looser level, and one save. Members read the same page with the controls off.
/// </summary>
public sealed class ApprovalsPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly ApprovalsViewModel model = Make<ApprovalsViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace6") };

    private readonly Select level = new() { Label = ApprovalsViewModel.LevelLabel };

    private readonly TextBlock about = Styles.Text(null, "DvTextParagraph");

    private readonly TextBlock serverNote = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock memberNote = Styles.Text(ApprovalsViewModel.MemberNote, "DvTextSecondary");

    private readonly Switch locked = new() { Label = ApprovalsViewModel.LockLabel, About = ApprovalsViewModel.LockAbout };

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote saved = new() { Kind = NoteKind.Ok };

    private readonly Button save = new() { Content = ApprovalsViewModel.SaveLabel, Kind = ButtonKind.Primary, HorizontalAlignment = HorizontalAlignment.Left };

    private string? noticeShown;

    private bool showing;

    #endregion

    #region Constructors

    public ApprovalsPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = ApprovalsViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(ApprovalsViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);

        AutomationProperties.SetAutomationId(level, "SpaceApprovalLevel");
        AutomationProperties.SetAutomationId(locked, "SpaceApprovalLevelLocked");
        AutomationProperties.SetAutomationId(save, "SaveApprovals");
        level.OnChanged(() => showing, model.Choose);
        locked.OnChanged(() => showing, model.Lock);
        save.Click += async (_, _) => await model.Save();

        ready.Children.Add(PageParts.Column(memberNote, level, about, serverNote, locked));
        ready.Children.Add(Styles.Text(ApprovalsViewModel.Unchanged, "DvTextSecondary"));
        ready.Children.Add(problem);
        ready.Children.Add(saved);
        ready.Children.Add(save);

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Approvals · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private void Refresh()
    {
        showing = true;
        try
        {
            ShowNotice();
            ready.Shown(model.State is ProjectScreenState.Ready);
            if (model.State is not ProjectScreenState.Ready)
            {
                return;
            }

            memberNote.Shown(!model.CanManage);
            level.Show(model.Choices, model.Level);
            level.Disabled = !model.CanManage || model.Working is not null;
            about.Show(model.About);
            serverNote.Show(model.ServerNote);
            serverNote.Shown(model.ServerNote is not null);
            locked.Show(model.Locked);
            locked.IsEnabled = model.CanManage && model.Working is null;
            problem.Show(model.Problem);
            saved.Show(model.Notice);
            save.Shown(model.CanManage);
            save.Content = model.Working ?? ApprovalsViewModel.SaveLabel;
            save.IsEnabled = model.HasChanges && model.Working is null;
        }
        finally
        {
            showing = false;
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
        notice.Content = state switch
        {
            null => null,
            "loading" => PageParts.Waiting(ApprovalsViewModel.Loading),
            _ => Failed(),
        };
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = ApprovalsViewModel.LoadFailedTitle,
            Cause = model.LoadProblem ?? string.Empty,
            ActionLabel = ApprovalsViewModel.TryAgain,
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    #endregion
}
