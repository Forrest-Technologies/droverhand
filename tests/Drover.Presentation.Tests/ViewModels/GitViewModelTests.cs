namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The git screen against a fake server: a host the operator has not set up, the first run, a sign-in by code that
/// is followed to its end and connects an account, a sign-in that finds no account, choosing which bots may use an
/// account, and a disconnect. The words a person reads and the accessible names of the controls are checked with
/// what the screen sends. Every account, bot and repository here is a sample.
/// </summary>
public sealed class GitViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string git = $"/api/spaces/{SpaceId}/git";

    private static readonly Guid attemptId = Guid.Parse("0196f1a0-0000-7000-8000-000000000010");

    private static readonly Guid accountId = Guid.Parse("0196f1a0-0000-7000-8000-000000000011");

    private static readonly Guid builderId = Guid.Parse("0196f1a0-0000-7000-8000-000000000012");

    private static readonly Guid reviewerId = Guid.Parse("0196f1a0-0000-7000-8000-000000000013");

    private static readonly Guid idleId = Guid.Parse("0196f1a0-0000-7000-8000-000000000014");

    private static readonly GitHostSummary readyHost =
        new("github", "GitHub", "github.com", null, "https://github.com/apps/sample-drover/installations/new", false);

    private readonly FakeTimeProvider time = new(new DateTimeOffset(2026, 11, 30, 9, 0, 0, TimeSpan.Zero));

    #endregion

    #region Constructors

    public GitViewModelTests()
    {
        SignedIn();
        Server.Answer("GET", git, new GitOverview([readyHost], []));
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot(builderId, "Builder"), Bot(reviewerId, "Reviewer"), Bot(idleId, "Idle")]);
        Server.Answer("POST", $"{git}/sign-in", new GitSignInStarted(attemptId, "https://github.com/login/device", "WXYZ-1234", time.GetUtcNow().AddMinutes(15), 5));
    }

    #endregion

    #region Properties

    private static GitAccountResponse Acme { get; } = new(
        accountId,
        "github",
        "GitHub",
        "acme",
        "organization",
        false,
        null,
        false,
        "Sam Sample",
        new(2026, 11, 29, 8, 0, 0, TimeSpan.Zero),
        [new(builderId, "Builder", "write", ["site", "docs"])]);

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_host_the_operator_has_not_set_up_says_what_is_missing_and_links_to_the_guide()
    {
        const string Missing = "This server has no GitHub app yet. Its operator registers one and sets its client id and private key, as the self-hosting guide describes.";
        Server.Answer("GET", git, new GitOverview([readyHost with { SetupProblem = Missing, InstallAddress = null }], []));
        var model = Model();

        await model.Open();

        model.State.Should().Be(GitScreenState.NotSetUp);
        model.NotSetUpTitle.Should().Be("GitHub is not set up on this server");
        model.SetupProblem.Should().Be(Missing, "the server's own sentence is shown as it wrote it");
        GitViewModel.GuideWords.Should().Be("Read the self-hosting guide");
        GitViewModel.SetupGuide.Should().EndWith("docs/self-hosting.md#git-hosts");
        model.IsFirstRun.Should().BeFalse("nothing can be connected until the operator sets the host up");
    }

    [Fact]
    public async Task The_first_run_names_the_one_thing_to_do()
    {
        var model = Model();

        await model.Open();

        model.State.Should().Be(GitScreenState.Ready);
        model.IsFirstRun.Should().BeTrue();
        model.EmptyTitle.Should().Be("No GitHub account connected");
        model.EmptyCause.Should().Be("Sign in to GitHub once, connect an account where this server's app is installed, then choose which bots may read or push to its repositories.");
        model.ConnectHostWords.Should().Be("Connect GitHub");
    }

    [Fact]
    public async Task A_load_that_fails_says_why_and_trying_again_loads_the_screen()
    {
        Server.Refuse("GET", git, HttpStatusCode.BadRequest, "The space could not be read.");
        var model = Model();

        await model.Open();

        model.State.Should().Be(GitScreenState.Failed);
        model.LoadProblem.Should().Be("The space could not be read.");
        GitViewModel.FailedTitle.Should().Be("DroverHand could not load the git accounts");
        GitViewModel.TryAgainWords.Should().Be("Try again");

        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        await model.Load();

        model.State.Should().Be(GitScreenState.Ready);
        model.Accounts.Should().ContainSingle().Which.Login.Should().Be("acme");
    }

    [Fact]
    public async Task A_member_is_told_who_sets_git_up()
    {
        Server.Refuse("GET", git, HttpStatusCode.Forbidden, "Only an owner or admin may do that.");
        var model = Model();

        await model.Open();

        model.State.Should().Be(GitScreenState.NotPermitted);
        GitViewModel.NotPermittedWords.Should().StartWith("Only an owner or admin of this space connects git accounts");
    }

    [Fact]
    public async Task Signing_in_shows_the_code_follows_the_server_until_done_and_connects_the_account_chosen()
    {
        Server.AnswerInTurn(
            "GET",
            $"{git}/sign-in/{attemptId}",
            new GitSignInProgress("waiting", [], null),
            new GitSignInProgress("done", [new("acme-id", "acme", "organization", false), new("sam-id", "sam", "user", true)], null));
        Server.Answer("POST", $"{git}/accounts", Acme with { Bots = [] });
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);

        model.Code.Should().Be("WXYZ-1234");
        model.CodePage.Should().Be("https://github.com/login/device");
        model.EnterCodeWords.Should().Be("Open GitHub, enter this code, and approve DroverHand.");
        model.OpenHostWords.Should().Be("Open GitHub", "the link's accessible name says where it goes");
        GitViewModel.CopyCodeWords.Should().Be("Copy code", "the copy button's accessible name says what it copies");
        GitViewModel.CodeName.Should().Be("Sign-in code");
        JsonSerializer.Deserialize<StartGitSignInRequest>(Server.Sent("POST", $"{git}/sign-in").Single(), JsonSerializerOptions.Web)
            .Should().Be(new StartGitSignInRequest("github"));

        time.Advance(TimeSpan.FromSeconds(5));
        await Eventually(() => Server.Sent("GET", $"{git}/sign-in/{attemptId}").Count() == 1);
        model.SignInStage.Should().Be(GitSignInStage.Waiting, "the person has not approved yet");
        time.Advance(TimeSpan.FromSeconds(5));
        await running;

        model.SignInStage.Should().Be(GitSignInStage.Done);
        model.Code.Should().BeNull("the code is gone once it is used");
        model.FoundWords.Should().Be("Signed in. Connect the accounts your bots may use.");
        model.Found.Select(account => (account.Login, account.Connected)).Should().Equal(("acme", false), ("sam", true));
        GitViewModel.ConnectAccountWords(model.Found[0]).Should().Be("Connect acme");
        GitViewModel.KindWords(model.Found[0].Kind).Should().Be("Organization");
        GitViewModel.KindWords(model.Found[1].Kind).Should().Be("Personal account");

        await model.Connect(model.Found[0]);

        JsonSerializer.Deserialize<ConnectGitAccountRequest>(Server.Sent("POST", $"{git}/accounts").Single(), JsonSerializerOptions.Web)
            .Should().Be(new ConnectGitAccountRequest(attemptId, "acme-id"));
        model.Accounts.Should().ContainSingle().Which.Login.Should().Be("acme");
        model.Found[0].Connected.Should().BeTrue("a connected account is marked and offers no button");
        model.Notice.Should().Be("acme is connected. Choose the bots that may use it.");
        model.IsFirstRun.Should().BeFalse();
    }

    [Fact]
    public async Task A_host_whose_app_is_not_set_up_still_connects_with_a_personal_access_token()
    {
        Server.Answer("GET", git, new GitOverview([readyHost with { SetupProblem = "This server has no GitHub app yet.", AcceptsPersonalAccess = true }], []));
        var model = Model();
        await model.Open();

        model.State.Should().Be(GitScreenState.Ready, "a token needs nothing the operator sets up");
        model.IsFirstRun.Should().BeTrue();
        model.AppReady.Should().BeFalse();
        model.ConnectHostWords.Should().Be("Use a personal access token");
        model.EmptyCause.Should().StartWith("Paste a personal access token for GitHub");

        await model.Begin();

        model.SignInStage.Should().Be(GitSignInStage.Token);
        Server.Sent("POST", $"{git}/sign-in").Should().BeEmpty("there is no app to sign in with");
    }

    [Fact]
    public async Task A_pasted_token_is_sent_once_cleared_from_the_screen_and_its_accounts_are_connected_by_the_attempt()
    {
        const string Pasted = "pat-sample-0000";
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], []));
        Server.Answer("POST", $"{git}/token", new GitTokenChecked(attemptId, [new("token:acme", "acme", "organization", false), new("token:sam", "sam", "user", false)]));
        Server.Answer("POST", $"{git}/accounts", Acme with { UsesPersonalAccess = true, Bots = [] });
        var model = Model();
        await model.Open();
        await model.OpenToken();

        model.TokenText = $"  {Pasted}\n";
        await model.CheckToken();

        JsonSerializer.Deserialize<CheckGitTokenRequest>(Server.Sent("POST", $"{git}/token").Single(), JsonSerializerOptions.Web)
            .Should().BeEquivalentTo(new CheckGitTokenRequest("github", Pasted), "the token is trimmed and sent to the server's check");
        model.TokenText.Should().BeEmpty("the screen does not keep the token once it is sent");
        model.SignInStage.Should().Be(GitSignInStage.Done);
        model.ByToken.Should().BeTrue();
        model.FoundWords.Should().Contain("A bot given one can do everything the token allows");
        model.Found.Select(account => account.Login).Should().Equal("acme", "sam");

        await model.Connect(model.Found[0]);

        JsonSerializer.Deserialize<ConnectGitAccountRequest>(Server.Sent("POST", $"{git}/accounts").Single(), JsonSerializerOptions.Web)
            .Should().Be(new ConnectGitAccountRequest(attemptId, "token:acme"));
        var account = model.Accounts.Single();
        model.Facts(account).Should().Be("Organization on GitHub with a personal access token. Connected by Sam Sample.");
        GitViewModel.BotLine(account, new GitBotAccessResponse(builderId, "Builder", "write", []))
            .Should().Be("Builder: everything the token allows", "a token's access is never shown as read or as chosen repositories");
    }

    [Fact]
    public async Task A_name_given_to_a_token_is_sent_with_its_account_and_shown_with_it()
    {
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], [], PersonalAccessIsPrivate: true));
        Server.Answer("POST", $"{git}/token", new GitTokenChecked(attemptId, [new("token:acme", "acme", "organization", false)]));
        Server.Answer("POST", $"{git}/accounts", Acme with { UsesPersonalAccess = true, Label = "Client work", IsPersonal = true, Bots = [] });
        var model = Model();
        await model.Open();
        await model.OpenToken();

        model.PersonalAccessIsPrivate.Should().BeTrue();
        model.TokenOwnerWords.Should().Be(GitViewModel.PersonalTokenWords);
        model.TokenText = "pat-sample-0002";
        model.LabelText = "  Client work ";
        await model.CheckToken();
        await model.Connect(model.Found[0]);

        JsonSerializer.Deserialize<ConnectGitAccountRequest>(Server.Sent("POST", $"{git}/accounts").Single(), JsonSerializerOptions.Web)
            .Should().Be(new ConnectGitAccountRequest(attemptId, "token:acme", "Client work"));
        model.Facts(model.Accounts.Single()).Should().Be(
            "Organization on GitHub with the personal access token “Client work”. Connected by Sam Sample. Only runs they start use this token.");
    }

    [Fact]
    public async Task A_token_without_a_name_sends_none_and_a_shared_token_says_who_may_use_it()
    {
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], []));
        Server.Answer("POST", $"{git}/token", new GitTokenChecked(attemptId, [new("token:acme", "acme", "organization", false)]));
        Server.Answer("POST", $"{git}/accounts", Acme with { UsesPersonalAccess = true, Bots = [] });
        var model = Model();
        await model.Open();
        await model.OpenToken();

        model.TokenOwnerWords.Should().Be(GitViewModel.SharedTokenWords);
        model.TokenText = "pat-sample-0003";
        model.LabelText = "   ";
        await model.CheckToken();
        await model.Connect(model.Found[0]);

        JsonSerializer.Deserialize<ConnectGitAccountRequest>(Server.Sent("POST", $"{git}/accounts").Single(), JsonSerializerOptions.Web)
            .Should().Be(new ConnectGitAccountRequest(attemptId, "token:acme", null));
    }

    [Fact]
    public async Task Seeing_what_a_token_reaches_lists_its_repositories_a_page_at_a_time_and_filters_them()
    {
        var tokenAccount = Acme with { UsesPersonalAccess = true, Label = "Client work", Bots = [] };
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], [tokenAccount]));
        Server.Answer("GET", $"{git}/accounts/{accountId}/repositories", (GitRepositoryResponse[])[new("website", false), new("api", true), new("docs", false)]);
        var model = Model();
        await model.Open();

        model.SeeReach(model.Accounts.Single());
        await Eventually(() => model.Reaching is { Repositories: not null });

        var list = model.Reaching!;
        list.Title.Should().Be("What “Client work” (acme) reaches");
        list.CountWords.Should().Be("3 repositories.");
        list.Window.Shown.Select(repository => repository.Name).Should().Equal("api", "docs", "website");

        model.FindInReach("do");

        list.Window.Shown.Select(repository => repository.Name).Should().Equal("docs");
        model.FindInReach("zzz");
        list.NoMatchWords.Should().Contain("zzz");
        model.StopSeeingReach();
        model.Reaching.Should().BeNull();
    }

    [Fact]
    public async Task What_a_token_reaches_says_why_when_the_host_cannot_be_asked()
    {
        var tokenAccount = Acme with { UsesPersonalAccess = true, Bots = [] };
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], [tokenAccount]));
        Server.Refuse("GET", $"{git}/accounts/{accountId}/repositories", HttpStatusCode.BadGateway, "That token is private to the person who connected it, so only they can see what it reaches.");
        var model = Model();
        await model.Open();

        model.SeeReach(model.Accounts.Single());
        await Eventually(() => model.Reaching is { Problem: not null });

        model.Reaching!.Problem.Should().Contain("private to the person who connected it");
    }

    [Fact]
    public async Task Disconnecting_a_token_private_to_someone_else_says_only_they_can()
    {
        var tokenAccount = Acme with { UsesPersonalAccess = true, IsPersonal = true, Bots = [] };
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], [tokenAccount], true));
        Server.Refuse("DELETE", $"{git}/accounts/{accountId}", HttpStatusCode.Forbidden, GitWords.NotYours);
        var model = Model();
        await model.Open();
        model.AskToDisconnect(model.Accounts.Single());

        await model.Disconnect();

        model.DisconnectProblem.Should().Be(GitWords.NotYours);
        model.Accounts.Should().ContainSingle("a refused disconnect leaves the account");
    }

    [Fact]
    public async Task A_token_the_host_does_not_accept_says_so_and_is_not_kept()
    {
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], []));
        Server.Refuse("POST", $"{git}/token", HttpStatusCode.BadRequest, "GitHub did not accept that token.");
        var model = Model();
        await model.Open();
        await model.OpenToken();

        model.TokenText = "pat-sample-0001";
        await model.CheckToken();

        model.SignInStage.Should().Be(GitSignInStage.Token, "the person can paste another");
        model.SignInSentence.Should().Be("GitHub did not accept that token.");
        model.TokenText.Should().BeEmpty();
    }

    [Fact]
    public async Task An_empty_token_is_not_sent()
    {
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], []));
        var model = Model();
        await model.Open();
        await model.OpenToken();

        await model.CheckToken();

        model.SignInSentence.Should().Be(GitViewModel.PasteFirstWords);
        Server.Sent("POST", $"{git}/token").Should().BeEmpty();
    }

    [Fact]
    public async Task Choosing_bots_for_a_token_account_offers_only_whether_the_bot_uses_it()
    {
        var tokenAccount = Acme with { UsesPersonalAccess = true, Bots = [new(builderId, "Builder", "write", [])] };
        Server.Answer("GET", git, new GitOverview([readyHost with { AcceptsPersonalAccess = true }], [tokenAccount]));
        var model = Model();
        await model.Open();

        model.ChooseBots(model.Accounts.Single());

        var choices = model.Choosing!.Choices;
        choices.Should().OnlyContain(choice => choice.ByToken && !choice.ChoosesRepositories);
        choices[0].Options.Select(option => option.Label).Should().Equal("None", "Uses the token");
        choices[0].Meaning.Should().Be("Gets everything the token allows.");
        model.Choosing.NeedsRepositories.Should().BeFalse("nothing is narrowed, so no repository list is read");
        Server.Sent("GET", $"{git}/accounts/{accountId}/repositories").Should().BeEmpty();
    }

    [Fact]
    public async Task A_check_that_does_not_reach_the_server_is_asked_again_and_the_sign_in_finishes()
    {
        Server.Answer("GET", $"{git}/sign-in/{attemptId}", new GitSignInProgress("done", [new("acme-id", "acme", "organization", false)], null));
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);

        // The person is in the browser approving; the phone drops the request this app had open.
        Server.Unreachable = true;
        time.Advance(TimeSpan.FromSeconds(5));
        await Eventually(() => model.SignInSentence is not null);
        model.SignInStage.Should().Be(GitSignInStage.Waiting, "a dropped check does not end the sign-in");
        model.SignInSentence.Should().Be(GitViewModel.RetryingWords);

        Server.Unreachable = false;
        time.Advance(TimeSpan.FromSeconds(5));
        await running;

        model.SignInStage.Should().Be(GitSignInStage.Done);
        model.SignInSentence.Should().BeNull("the note goes once a check gets through");
        model.Found.Should().ContainSingle().Which.Login.Should().Be("acme");
    }

    [Fact]
    public async Task A_server_that_stays_unreachable_ends_the_sign_in_with_why_once_the_code_runs_out()
    {
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);
        Server.Unreachable = true;

        while (!running.IsCompleted)
        {
            time.Advance(TimeSpan.FromMinutes(1));
            await Task.Delay(10, TestContext.Current.CancellationToken);
        }

        await running;
        model.SignInStage.Should().Be(GitSignInStage.Ended);
        model.SignInSentence.Should().Be(Failures.Unreachable);
    }

    [Fact]
    public async Task A_sign_in_that_reaches_no_account_says_the_app_is_not_installed_and_offers_both_ways_on()
    {
        Server.Answer("GET", $"{git}/sign-in/{attemptId}", new GitSignInProgress("done", [], null));
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);
        time.Advance(TimeSpan.FromSeconds(5));
        await running;

        model.SignInStage.Should().Be(GitSignInStage.Done);
        model.Found.Should().BeEmpty();
        model.FoundWords.Should().Be("The GitHub app for this server is not installed on any account you can reach. Add it to an account, then sign in again.");
        model.InstallAddress.Should().Be("https://github.com/apps/sample-drover/installations/new");
        model.AddAppWords.Should().Be("Add the app on GitHub");
        GitViewModel.SignInAgainWords.Should().Be("Sign in again");
    }

    [Fact]
    public async Task A_refused_sign_in_shows_the_servers_sentence()
    {
        Server.Answer("GET", $"{git}/sign-in/{attemptId}", new GitSignInProgress("refused", [], "You declined the sign-in on GitHub."));
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);
        time.Advance(TimeSpan.FromSeconds(5));
        await running;

        model.SignInStage.Should().Be(GitSignInStage.Ended);
        model.SignInSentence.Should().Be("You declined the sign-in on GitHub.");
    }

    [Fact]
    public async Task A_code_that_runs_out_says_so_and_stops_asking()
    {
        Server.Answer("GET", $"{git}/sign-in/{attemptId}", new GitSignInProgress("waiting", [], null));
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);
        for (var step = 0; step < 1000 && !running.IsCompleted; step++)
        {
            time.Advance(TimeSpan.FromSeconds(5));
            await Task.Delay(TimeSpan.FromMilliseconds(5), TestContext.Current.CancellationToken);
        }

        await running;

        model.SignInStage.Should().Be(GitSignInStage.Ended);
        model.SignInSentence.Should().Be("The code ran out before it was approved on GitHub. Sign in again for a new one.");
    }

    [Fact]
    public async Task Closing_the_screen_stops_following_the_sign_in()
    {
        Server.Answer("GET", $"{git}/sign-in/{attemptId}", new GitSignInProgress("waiting", [], null));
        var model = Model();
        await model.Open();

        var running = model.StartSignIn();
        await Eventually(() => model.SignInStage is GitSignInStage.Waiting);
        model.Close();
        await running;
        time.Advance(TimeSpan.FromMinutes(1));

        Server.Sent("GET", $"{git}/sign-in/{attemptId}").Should().BeEmpty("nothing reads the sign-in once the screen let it go");
    }

    [Fact]
    public async Task A_connected_account_says_who_connected_it_and_what_each_bot_may_do()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme with { Bots = [.. Acme.Bots, new(reviewerId, "Reviewer", "read", [])] }]));
        var model = Model();
        await model.Open();

        var account = model.Accounts.Single();
        model.Facts(account).Should().Be("Organization on GitHub. Connected by Sam Sample.");
        account.Bots.Select(bot => GitViewModel.BotLine(account, bot)).Should().Equal("Builder: write, 2 repositories", "Reviewer: read, every repository");
        GitViewModel.ChooseBotsName(account).Should().Be("Choose bots for acme");
        GitViewModel.MoreName(account).Should().Be("More for acme");
        GitViewModel.DisconnectItemWords(account).Should().Be("Disconnect acme");
        GitViewModel.RepositoryWords(1).Should().Be("1 repository");
    }

    [Fact]
    public async Task Choosing_bots_sends_every_bot_that_may_use_the_account_with_its_level_and_repositories()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        Server.Answer("GET", $"{git}/accounts/{accountId}/repositories", (GitRepositoryResponse[])[new("site", false), new("docs", false), new("api", true)]);
        Server.Answer("PUT", $"{git}/accounts/{accountId}/access", Acme with
        {
            Bots = [new(builderId, "Builder", "write", ["api", "docs"]), new(reviewerId, "Reviewer", "read", [])],
        });
        var model = Model();
        await model.Open();

        model.ChooseBots(model.Accounts.Single());
        await Eventually(() => model.Choosing?.Repositories is not null);
        var draft = model.Choosing!;

        model.ChooseTitle.Should().Be("Bots that may use acme");
        draft.Choices.Select(choice => (choice.BotName, choice.Access, choice.Every)).Should().Equal(
            ("Builder", "write", false), ("Reviewer", "none", true), ("Idle", "none", true));
        draft.Choices[0].LevelName.Should().Be("Git access for Builder", "each bot's choice is named for it");
        draft.Choices[0].ReachName.Should().Be("Repositories Builder may use");
        draft.Choices[0].FindName.Should().Be("Find a repository for Builder");
        GitBotChoice.Levels.Select(level => level.Label).Should().Equal("None", "Read", "Write");
        GitBotChoice.Reaches.Select(reach => reach.Label).Should().Equal("Every repository", "Chosen ones");
        draft.Choices[0].Window.Shown.Select(repository => repository.Name).Should().Equal("api", "docs", "site");
        GitBotChoice.RepositoryName(draft.Repositories![0]).Should().Be("api, private", "a private repository says so to assistive technology");

        model.SetAccess(reviewerId, "read");
        model.SetRepository(builderId, "api", true);
        model.SetRepository(builderId, "site", false);
        draft.Choices[1].Meaning.Should().Be("May clone and pull.");
        draft.Choices[0].Meaning.Should().Be("May clone, pull, and push.");
        draft.Choices[0].ChosenWords.Should().Be("2 chosen.");
        await model.SaveAccess();

        JsonSerializer.Deserialize<SetGitAccessRequest>(Server.Sent("PUT", $"{git}/accounts/{accountId}/access").Single(), JsonSerializerOptions.Web)!
            .Bots!.Select(bot => (bot.BotId, bot.Access, string.Join(",", bot.Repositories!)))
            .Should().Equal((builderId, "write", "api,docs"), (reviewerId, "read", string.Empty));
        model.Choosing.Should().BeNull("the sheet closes once the server saved it");
        model.Notice.Should().Be("Saved. 2 bots may use acme.");
        model.Accounts.Single().Bots.Should().HaveCount(2);
    }

    [Fact]
    public async Task A_bot_set_to_chosen_repositories_with_none_chosen_is_not_sent_as_every_repository()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme with { Bots = [] }]));
        Server.Answer("GET", $"{git}/accounts/{accountId}/repositories", (GitRepositoryResponse[])[new("site", false)]);
        var model = Model();
        await model.Open();
        model.ChooseBots(model.Accounts.Single());

        model.SetAccess(reviewerId, "read");
        model.SetEvery(reviewerId, false);
        await model.SaveAccess();

        model.Choosing!.Problem.Should().Be("Choose at least one repository for Reviewer, or give it every repository.");
        Server.Sent("PUT", $"{git}/accounts/{accountId}/access").Should().BeEmpty();
    }

    [Fact]
    public async Task Repositories_that_cannot_be_read_show_the_servers_sentence()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        Server.Refuse("GET", $"{git}/accounts/{accountId}/repositories", HttpStatusCode.BadGateway, "GitHub did not answer. Try again in a minute.");
        var model = Model();
        await model.Open();

        model.ChooseBots(model.Accounts.Single());
        await Eventually(() => model.Choosing?.RepositoriesProblem is not null);

        model.Choosing!.RepositoriesProblem.Should().Be("GitHub did not answer. Try again in a minute.");
        model.Choosing.Repositories.Should().BeNull();
    }

    [Fact]
    public async Task A_thousand_repositories_are_shown_a_page_at_a_time_and_found_by_name()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        Server.Answer("GET", $"{git}/accounts/{accountId}/repositories", Enumerable.Range(0, 1000).Select(index => new GitRepositoryResponse($"sample-{index:0000}", false)).ToArray());
        var model = Model();
        await model.Open();
        model.ChooseBots(model.Accounts.Single());
        await Eventually(() => model.Choosing?.Repositories is not null);
        var builder = model.Choosing!.Choices[0];

        builder.Window.Shown.Should().HaveCountLessThanOrEqualTo(60, "the sheet draws a page, never the whole list");
        builder.Window.Shown[0].Name.Should().Be("sample-0000");
        builder.Window.Later.Should().BePositive();
        model.ShowLater(builderId);
        builder.Window.Shown.Should().HaveCountLessThanOrEqualTo(90);
        builder.LaterWords.Should().Be("Show more repositories");

        model.Find(builderId, "0999");
        builder.Window.Shown.Select(repository => repository.Name).Should().Equal("sample-0999");

        model.Find(builderId, "none-such");
        builder.Matching.Should().BeEmpty();
        builder.NoMatchWords.Should().Be("No repository name holds “none-such”.");
    }

    [Fact]
    public async Task Disconnecting_asks_first_says_what_bots_lose_and_removes_the_account()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        Server.Answer("DELETE", $"{git}/accounts/{accountId}", HttpStatusCode.NoContent);
        var model = Model();
        await model.Open();

        model.AskToDisconnect(model.Accounts.Single());

        Server.Sent("DELETE", $"{git}/accounts/{accountId}").Should().BeEmpty("nothing is removed until the person confirms");
        model.DisconnectTitle.Should().Be("Disconnect acme");
        model.DisconnectBody.Should().Be("Bots that use acme lose access on their next git command. Nothing changes on GitHub.");
        GitViewModel.KeepWords.Should().Be("Keep account");
        GitViewModel.DisconnectWords.Should().Be("Disconnect");

        await model.Disconnect();

        Server.Sent("DELETE", $"{git}/accounts/{accountId}").Should().ContainSingle();
        model.Accounts.Should().BeEmpty();
        model.Disconnecting.Should().BeNull();
        model.Notice.Should().Be("acme is disconnected. No bot can use it.");
        model.IsFirstRun.Should().BeTrue("with nothing connected the screen offers to connect again");
    }

    [Fact]
    public async Task Keeping_the_account_closes_the_question_and_sends_nothing()
    {
        Server.Answer("GET", git, new GitOverview([readyHost], [Acme]));
        var model = Model();
        await model.Open();

        model.AskToDisconnect(model.Accounts.Single());
        model.KeepAccount();

        model.Disconnecting.Should().BeNull();
        Server.Requests.Should().NotContain(request => request.Method == "DELETE");
    }

    #endregion

    #region Private Methods

    private GitViewModel Model() => new(Server.CreateApi(), Session, time, NullLogger<GitViewModel>.Instance);

    private static BotSummary Bot(Guid id, string name) =>
        new(id, name, name.ToLowerInvariant(), "Sample instructions", Guid.Empty, "sample-model", "active");

    #endregion
}
