#if DEBUG
namespace Drover.Native.Pages;

/// <summary>
/// The git screen against the gallery's sample server, for pictures with no server and no git host: a development
/// build started with <c>DROVER_DEV_GALLERY=git</c> shows it in the state <c>DROVER_DEV_STATE</c> names
/// (<c>not-set-up</c>, <c>token</c>, <c>waiting</c>, <c>accounts</c>, <c>choose</c>, <c>reach</c>), as wide as <c>DROVER_DEV_WIDTH</c> says and light
/// when <c>DROVER_DEV_MODE</c> says so, in a window that tall when <c>DROVER_DEV_HEIGHT</c> says so. Every account, bot, repository and code is a sample, and the screen says so.
/// </summary>
internal static class GitSamples
{
    #region Private Fields

    private static readonly string git = $"{SampleServer.Space}/git";

    private static readonly Guid accountId = Guid.Parse("00000000-0000-7000-8000-0000000000a1");

    private static readonly Guid secondAccountId = Guid.Parse("00000000-0000-7000-8000-0000000000a2");

    private static readonly Guid tokenAccountId = Guid.Parse("00000000-0000-7000-8000-0000000000a3");

    private static readonly Guid builderId = Guid.Parse("00000000-0000-7000-8000-0000000000b1");

    private static readonly Guid reviewerId = Guid.Parse("00000000-0000-7000-8000-0000000000b2");

    private static readonly Guid writerId = Guid.Parse("00000000-0000-7000-8000-0000000000b3");

    private static readonly GitHostSummary host =
        new("github", "GitHub", "github.com", null, "https://github.com/apps/sample-app/installations/new", true);

    private static readonly GitAccountResponse organization = new(
        accountId,
        "github",
        "GitHub",
        "sample-org",
        "organization",
        false,
        null,
        false,
        "Sample person",
        new(2026, 11, 28, 9, 0, 0, TimeSpan.Zero),
        [new(builderId, "Sample builder", "write", ["sample-site", "sample-docs"]), new(reviewerId, "Sample reviewer", "read", [])]);

    private static readonly GitAccountResponse person = new(
        secondAccountId, "github", "GitHub", "sample-person", "user", false, null, false, "Sample person", new(2026, 11, 28, 9, 5, 0, TimeSpan.Zero), []);

    private static readonly GitAccountResponse token = new(
        tokenAccountId,
        "github",
        "GitHub",
        "sample-client",
        "organization",
        true,
        "Sample client token",
        true,
        "Sample person",
        new(2026, 11, 29, 9, 0, 0, TimeSpan.Zero),
        [new(builderId, "Sample builder", "write", [])]);

    #endregion

    #region Public Methods

    public static FrameworkElement Screen(Window window)
    {
        var state = Environment.GetEnvironmentVariable("DROVER_DEV_STATE") ?? "accounts";
        var server = Server(state);
        var (api, session) = server.Connect();
        var model = new GitViewModel(api, session, TimeProvider.System, Log.For<GitViewModel>());

        var column = new StackPanel { Spacing = Tokens.Number("DvSpace5"), Padding = new(Tokens.Number("DvSpace4"), Tokens.Number("DvSpace5"), Tokens.Number("DvSpace4"), Tokens.Number("DvSpace7")) };
        column.Children.Add(new ScreenHeader { Title = GitViewModel.ScreenTitle });
        column.Children.Add(PageParts.Row(new Badge { Text = "Sample content" }, Styles.Text("Every account, bot, repository and code here is a sample.", "DvTextSecondary")));
        column.Children.Add(new GitView(model));

        var page = new Grid { HorizontalAlignment = HorizontalAlignment.Left };
        if (double.TryParse(Environment.GetEnvironmentVariable("DROVER_DEV_WIDTH"), System.Globalization.CultureInfo.InvariantCulture, out var width))
        {
            page.Width = width;
        }

        if (int.TryParse(Environment.GetEnvironmentVariable("DROVER_DEV_HEIGHT"), System.Globalization.CultureInfo.InvariantCulture, out var height))
        {
            window.AppWindow.Resize(new(width > 0 ? (int)width : 1280, height));
        }

        page.RequestedTheme = Environment.GetEnvironmentVariable("DROVER_DEV_MODE") is "light" ? ElementTheme.Light : ElementTheme.Dark;
        page.Children.Add(new Yard());
        page.Children.Add(new ScrollViewer { Content = column, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, IsTabStop = false });
        page.WhenShownOrRethemed(() => page.Background = Tokens.Brush(page, "DvBg0"));
        page.Loaded += async (_, _) => await Show(model, state);
        return page;
    }

    #endregion

    #region Private Methods

    private static SampleServer Server(string state)
    {
        var server = new SampleServer()
            .Answer("GET", $"{SampleServer.Space}/bots", (BotSummary[])[Bot(builderId, "Sample builder"), Bot(reviewerId, "Sample reviewer"), Bot(writerId, "Sample writer")])
            .Answer("POST", $"{git}/sign-in", new GitSignInStarted(Guid.Parse("00000000-0000-7000-8000-0000000000c1"), "https://github.com/login/device", "SAMP-LE00", DateTimeOffset.UtcNow.AddMinutes(15), 5))
            .Hold("GET", $"{git}/sign-in/00000000-0000-7000-8000-0000000000c1")
            .Answer("GET", $"{git}/accounts/{tokenAccountId}/repositories", Enumerable.Range(1, 12).Select(index => new GitRepositoryResponse($"sample-client-repository-{index:00}", index % 2 == 0)).ToArray())
            .Answer("GET", $"{git}/accounts/{accountId}/repositories", Enumerable.Range(1, 40).Select(index => new GitRepositoryResponse($"sample-repository-{index:00}", index % 3 == 0)).Prepend(new("sample-docs", false)).Prepend(new("sample-site", false)).ToArray());

        return state switch
        {
            "token" => server.Answer("GET", git, new GitOverview(
                [host with { SetupProblem = "This server has no GitHub app yet." }],
                [],
                true)),
            "not-set-up" => server.Answer("GET", git, new GitOverview(
                [host with
                {
                    AcceptsPersonalAccess = false,
                    SetupProblem = "This server has no GitHub app yet. Its operator registers one and sets its client id and private key, as the self-hosting guide describes.",
                }],
                [])),
            "waiting" => server.Answer("GET", git, new GitOverview([host], [])),
            _ => server.Answer("GET", git, new GitOverview([host], [organization, person, token], true)),
        };
    }

    private static async Task Show(GitViewModel model, string state)
    {
        await model.Load();
        if (state is "waiting")
        {
            _ = model.StartSignIn();
        }
        else if (state is "token")
        {
            await model.OpenToken();
        }
        else if (state is "choose")
        {
            model.ChooseBots(model.Accounts[0]);
        }
        else if (state is "reach")
        {
            model.SeeReach(model.Accounts[^1]);
        }
    }

    private static BotSummary Bot(Guid id, string name) =>
        new(id, name, name.Replace(' ', '-').ToLowerInvariant(), "Sample instructions", Guid.Empty, "sample-model", "active");

    #endregion
}
#endif
