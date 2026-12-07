namespace Drover.Native.Pages;

/// <summary>
/// Let bots use git: connect a GitHub account and choose which bots may read or push to which repositories. The
/// header names the screen and, once an account is connected, offers to connect another; <see cref="GitView"/> holds
/// the rest.
/// </summary>
public sealed class GitPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly GitViewModel model = Make<GitViewModel>();

    private readonly ScreenHeader header = new() { Title = GitViewModel.ScreenTitle };

    private readonly IconButton connect = new() { Icon = IconName.Plus, Label = "Connect", VerticalAlignment = VerticalAlignment.Center };

    #endregion

    #region Constructors

    public GitPage()
    {
        AutomationProperties.SetAutomationId(connect, "ConnectGitAccount");
        connect.Click += async (_, _) => await model.Begin();
        header.Actions.Add(connect);
        layout.Body.Add(header);
        layout.Body.Add(new GitView(model));
        model.PropertyChanged += (_, _) => ShowConnect();
        Unloaded += (_, _) => model.Close();
        Content = layout;
        ShowConnect();
    }

    #endregion

    #region Properties

    public override string Title => "Git · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    // Connecting another account is offered once one is connected; before that the empty state offers it.
    private void ShowConnect()
    {
        connect.Label = model.ConnectHostWords;
        connect.Visibility = model.State is GitScreenState.Ready && model.Accounts.Count > 0 && model.SignInStage is GitSignInStage.None
            ? Visibility.Visible
            : Visibility.Collapsed;
    }

    #endregion
}
