namespace Drover.Presentation.ViewModels;

/// <summary>What the git screen shows as a whole, before its accounts.</summary>
public enum GitScreenState
{
    Loading,

    /// <summary>The server could not be read; the sentence says why and the action tries again.</summary>
    Failed,

    /// <summary>The person is a member, not an owner or admin, of the space.</summary>
    NotPermitted,

    /// <summary>The server's operator has not set the git host up; the server's sentence says what is missing.</summary>
    NotSetUp,

    Ready,
}

/// <summary>Where a sign-in at the git host stands on this screen.</summary>
public enum GitSignInStage
{
    /// <summary>No sign-in is shown.</summary>
    None,

    /// <summary>The server is asked for a code.</summary>
    Starting,

    /// <summary>The person enters the code at the host; the screen reads the server's progress until it ends.</summary>
    Waiting,

    /// <summary>The person signed in; the accounts they may connect are listed.</summary>
    Done,

    /// <summary>It ended without a sign-in; the sentence says why and the action starts again.</summary>
    Ended,

    /// <summary>The person pastes a personal access token to be checked, instead of signing in with a code.</summary>
    Token,
}

/// <summary>
/// The git screen of a space. Its job: let bots use git, by connecting an account at the git host and choosing which
/// bots may read or push to which repositories. An owner or admin signs in at the host once with a code, connects the
/// accounts where the server's app is installed, and chooses per bot: no access, read, or write, to every repository
/// or to chosen ones. A person may instead paste a personal access token, which the server checks and stores; a host
/// cannot narrow one, so a bot given its account gets everything the token allows. No token reaches this device from
/// the server. The sentences the server writes (what the operator has not set up,
/// a refusal) are shown as the server wrote them.
/// </summary>
public sealed partial class GitViewModel(DroverApi api, SessionState session, TimeProvider time, ILogger<GitViewModel> logger) : ObservableObject
{
    #region Private Fields

    /// <summary>The self-hosting guide's section on git hosts, for an operator who has not set one up.</summary>
    public const string SetupGuide = "https://github.com/Forrest-Technologies/droverhand/blob/main/docs/self-hosting.md#git-hosts";

    public const string ScreenTitle = "Git";

    public const string LoadingWords = "Loading the git accounts.";

    public const string FailedTitle = "DroverHand could not load the git accounts";

    public const string TryAgainWords = "Try again";

    public const string NotPermittedWords =
        "Only an owner or admin of this space connects git accounts and chooses which bots use them. Ask one of them for access.";

    public const string GuideWords = "Read the self-hosting guide";

    public const string CopyCodeWords = "Copy code";

    public const string CodeName = "Sign-in code";

    public const string WaitingWords = "Waiting for you to approve. This screen updates by itself.";

    public const string RetryingWords = "The last check did not reach the server. This screen keeps asking until the code runs out.";

    public const string CancelWords = "Cancel";

    public const string SignInAgainWords = "Sign in again";

    public const string CloseSignInWords = "Close sign-in";

    public const string ConnectedWords = "Connected";

    public const string ChooseBotsWords = "Choose bots";

    public const string KeepWords = "Keep account";

    public const string DisconnectWords = "Disconnect";

    public const string SaveWords = "Save access";

    public const string NoBotsWords = "This space has no bots yet. Make a bot first, then come back to give it git.";

    public const string NoBotUsesWords = "No bot may use this account yet.";

    public const string TokenFieldName = "Personal access token";

    public const string TokenHint = "Stored encrypted on this server. It is not shown again.";

    public const string CheckTokenWords = "Check token";

    public const string UseAnotherTokenWords = "Use another token";

    public const string TokenHelpWords =
        "Paste a token you made at the host. It needs read access to the repositories bots will use, and write access if they push. "
        + "A host cannot narrow a token for one bot: a bot you give its account can do everything the token allows. Limit the token itself.";

    public const string LabelFieldName = "Name for this token (optional)";

    public const string LabelHint = "So you can tell tokens apart, such as “Client work”.";

    public const string PersonalTokenWords = "This token stays private to you. Only runs you start can use it, and no one else on this server can see or change it.";

    public const string SharedTokenWords = "This token is shared with the space: any bot you give its account can use it, in anyone's run.";

    public const string SeeReachWords = "See what this token reaches";

    public const string PasteFirstWords = "Paste a personal access token.";

    /// <summary>The shortest pause between two reads of a sign-in, whatever the server asks for.</summary>
    private static readonly TimeSpan shortestPause = TimeSpan.FromSeconds(1);

    private CancellationTokenSource? following;

    /// <summary>The server's attempt that holds a checked token's accounts; null for a sign-in with a code.</summary>
    private Guid? tokenAttempt;

    private bool byToken;

    #endregion

    #region Properties

    public GitOverview? Overview { get; private set; }

    public string? LoadProblem { get; private set; }

    public bool NotPermitted { get; private set; }

    /// <summary>The host this server offers. The server lists one; a list with none reads as a host not set up.</summary>
    public GitHostSummary? Host => Overview is { Hosts.Count: > 0 } overview ? overview.Hosts[0] : null;

    public string HostName => Host?.DisplayName ?? "the git host";

    public List<GitAccountResponse> Accounts { get; private set; } = [];

    /// <summary>Every bot in the space, for the sheet that chooses which may use an account.</summary>
    public IReadOnlyList<BotSummary> Bots { get; private set; } = [];

    /// <summary>One sentence after a change: what was connected, saved, or disconnected.</summary>
    public string? Notice { get; private set; }

    public GitScreenState State => (LoadProblem, NotPermitted, Overview) switch
    {
        ({ }, _, _) => GitScreenState.Failed,
        (_, true, _) => GitScreenState.NotPermitted,
        (_, _, null) => GitScreenState.Loading,
        _ when SetupProblem is not null && !AcceptsTokens => GitScreenState.NotSetUp,
        _ => GitScreenState.Ready,
    };

    /// <summary>True when the server's registration at the host is ready, so a person may sign in with a code.</summary>
    public bool AppReady => Host is { SetupProblem: null };

    /// <summary>True when a person may paste a personal access token, which needs nothing set up by the operator.</summary>
    public bool AcceptsTokens => Host is { AcceptsPersonalAccess: true };

    /// <summary>The words of the one action that starts connecting: a sign-in with a code, or a token when the host's app is not set up.</summary>
    public string TokenWords => "Use a personal access token";

    /// <summary>What the operator has not set up, as the server says it.</summary>
    public string? SetupProblem => Overview is null ? null : Host is null ? "This server offers no git host yet. Its operator sets one up." : Host.SetupProblem;

    public string NotSetUpTitle => $"{(Host is null ? "Git" : HostName)} is not set up on this server";

    public string ConnectHostWords => AppReady ? $"Connect {HostName}" : TokenWords;

    public string EmptyTitle => $"No {HostName} account connected";

    public string EmptyCause => AppReady
        ? $"Sign in to {HostName} once, connect an account where this server's app is installed, then choose which bots may read or push to its repositories."
        : $"Paste a personal access token for {HostName}, connect the accounts it reaches, then choose which bots may use them.";

    /// <summary>The screen's first-run state: ready, nothing connected and no sign-in shown.</summary>
    public bool IsFirstRun => State is GitScreenState.Ready && Accounts.Count == 0 && SignInStage is GitSignInStage.None;

    // The server decides this for every request. Here it only keeps the screen from offering what it would refuse.
    public bool CanManage => session.Space?.Role is "owner" or "admin";

    /// <summary>True while a change is on its way to the server, so its buttons are not pressed twice.</summary>
    public bool Busy { get; private set; }

    public GitSignInStage SignInStage { get; private set; }

    /// <summary>The sign-in under way: its code and the host's page. Null before one starts.</summary>
    public GitSignInStarted? SignIn { get; private set; }

    /// <summary>The accounts a finished sign-in may connect.</summary>
    public IReadOnlyList<GitSignInAccount> Found { get; private set; } = [];

    /// <summary>The sentence of the sign-in's state: why it ended, or why a connect failed.</summary>
    public string? SignInSentence { get; private set; }

    /// <summary>The code, when the person is to enter it at the host.</summary>
    public string? Code => SignInStage is GitSignInStage.Waiting ? SignIn?.UserCode : null;

    /// <summary>The host's page where the code is entered, https only.</summary>
    public string? CodePage => SignInStage is GitSignInStage.Waiting ? Https(SignIn?.VerificationAddress) : null;

    public string OpenHostWords => $"Open {HostName}";

    public string EnterCodeWords => $"Open {HostName}, enter this code, and approve DroverHand.";

    public string FoundWords => (byToken, Found.Count) switch
    {
        (true, 0) => "That token reaches no account. Give it access to at least one repository at the host, then use it again.",
        (true, _) => "The token works. Connect the accounts your bots may use. A bot given one can do everything the token allows.",
        (_, 0) => $"The {HostName} app for this server is not installed on any account you can reach. Add it to an account, then sign in again.",
        _ => "Signed in. Connect the accounts your bots may use.",
    };

    /// <summary>True when the accounts found came from a pasted token rather than a sign-in with a code.</summary>
    public bool ByToken => byToken;

    /// <summary>True when a token pasted here is private to the person who pastes it, because of how this server is run.</summary>
    public bool PersonalAccessIsPrivate => Overview?.PersonalAccessIsPrivate ?? false;

    /// <summary>Who may use a token pasted here, in one sentence.</summary>
    public string TokenOwnerWords => PersonalAccessIsPrivate ? PersonalTokenWords : SharedTokenWords;

    /// <summary>The name the person gives the token being connected. Sent with the account they connect; empty means unnamed.</summary>
    public string LabelText { get; set; } = string.Empty;

    /// <summary>The account whose token's repositories are being read, while their sheet is open.</summary>
    public GitRepositoryList? Reaching { get; private set; }

    /// <summary>What the person pastes. Cleared as soon as it is sent; never written to a log.</summary>
    public string TokenText { get; set; } = string.Empty;

    /// <summary>Where a person adds the server's app to another account, https only, or null when the server gives none.</summary>
    public string? InstallAddress => Https(Host?.InstallAddress);

    public string AddAppWords => $"Add the app on {HostName}";

    /// <summary>The account a person is asked to confirm disconnecting.</summary>
    public GitAccountResponse? Disconnecting { get; private set; }

    public string DisconnectTitle => Disconnecting is { } account ? $"Disconnect {account.Login}" : string.Empty;

    public string DisconnectBody => Disconnecting is { } account
        ? $"Bots that use {account.Login} lose access on their next git command. Nothing changes on {HostName}."
        : string.Empty;

    public string? DisconnectProblem { get; private set; }

    /// <summary>The bots being chosen for an account, while its sheet is open.</summary>
    public GitBotsDraft? Choosing { get; private set; }

    public string ChooseTitle => Choosing is { } draft ? $"Bots that may use {draft.Account.Login}" : string.Empty;

    #endregion

    #region Public Methods

    public async Task Open()
    {
        if (await session.Load() is not null)
        {
            await Load();
        }
    }

    public async Task Load()
    {
        LoadProblem = null;
        NotPermitted = false;
        Overview = null;
        Changed();

        try
        {
            Overview = await api.GetGitOverview(SpaceId);
            Accounts = [.. Overview.Accounts];
            Bots = await api.ListBots(SpaceId);
        }
        catch (DroverApiException refused) when (refused.StatusCode is HttpStatusCode.Forbidden)
        {
            logger.LogInformation("The {Screen} screen is not open to this person", nameof(GitViewModel));
            NotPermitted = true;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(GitViewModel));
            LoadProblem = Failures.Sentence(exception);
        }

        Changed();
    }

    /// <summary>Stops reading a sign-in's progress, as when the screen closes. The server forgets the attempt by itself.</summary>
    public void Close()
    {
        following?.Cancel();
        following = null;
    }

    public void ClearNotice()
    {
        Notice = null;
        Changed();
    }

    public static string KindWords(string kind) => kind is "organization" ? "Organization" : "Personal account";

    /// <summary>Who connected an account and what it is, in one line under its login.</summary>
    public string Facts(GitAccountResponse account)
    {
        var how = account.UsesPersonalAccess
            ? account.Label is { Length: > 0 } label ? $" with the personal access token “{label}”" : " with a personal access token"
            : string.Empty;
        var by = account.ConnectedBy is { Length: > 0 } person ? $" Connected by {person}." : string.Empty;
        var ownerNote = account.IsPersonal ? " Only runs they start use this token." : string.Empty;
        return $"{KindWords(account.Kind)} on {account.HostName}{how}.{by}{ownerNote}";
    }

    /// <summary>What one bot may do with an account: "Builder: write, 2 repositories", or "Builder: everything the token allows".</summary>
    public static string BotLine(GitAccountResponse account, GitBotAccessResponse bot) => account.UsesPersonalAccess
        ? $"{bot.BotName}: everything the token allows"
        : $"{bot.BotName}: {bot.Access}, {RepositoryWords(bot.Repositories.Count)}";

    public static string RepositoryWords(int count) => count switch
    {
        0 => "every repository",
        1 => "1 repository",
        _ => $"{count} repositories",
    };

    public static string ConnectAccountWords(GitSignInAccount account) => $"Connect {account.Login}";

    public static string ChooseBotsName(GitAccountResponse account) => $"Choose bots for {account.Login}";

    public static string MoreName(GitAccountResponse account) => $"More for {account.Login}";

    public static string SeeReachItemWords(GitAccountResponse account) => $"{SeeReachWords} in {account.Login}";

    public static string DisconnectItemWords(GitAccountResponse account) => $"Disconnect {account.Login}";

    #endregion

    #region Signing In

    /// <summary>Asks the server for a code, shows it, and reads the sign-in's progress until it ends or the screen closes.</summary>
    public async Task StartSignIn()
    {
        if (Host is not { } host || SignInStage is GitSignInStage.Starting or GitSignInStage.Waiting)
        {
            return;
        }

        Close();
        var stop = new CancellationTokenSource();
        following = stop;
        (SignIn, Found, SignInSentence, Notice, tokenAttempt, byToken, TokenText) = (null, [], null, null, null, false, string.Empty);
        SettleSignIn(GitSignInStage.Starting);

        try
        {
            var started = await api.StartGitSignIn(SpaceId, new(host.Kind), stop.Token);
            SignIn = started;
            SettleSignIn(GitSignInStage.Waiting);
            await Follow(started, stop.Token);
        }
        catch (OperationCanceledException) when (stop.IsCancellationRequested)
        {
            logger.LogInformation("A git sign-in stopped being followed because the screen let it go");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A git sign-in could not go on");
            EndSignIn(exception is DroverApiException { StatusCode: HttpStatusCode.NotFound } ? CodeRanOut : Failures.Sentence(exception));
        }
        finally
        {
            if (following == stop)
            {
                following = null;
            }

            stop.Dispose();
        }
    }

    /// <summary>Starts connecting the way this server allows: a sign-in with a code, or a pasted token when the host's app is not set up.</summary>
    public Task Begin() => AppReady ? StartSignIn() : OpenToken();

    /// <summary>Shows the field where a personal access token is pasted.</summary>
    public Task OpenToken()
    {
        if (!AcceptsTokens || Busy || SignInStage is GitSignInStage.Starting or GitSignInStage.Waiting)
        {
            return Task.CompletedTask;
        }

        Close();
        (SignIn, Found, SignInSentence, Notice, tokenAttempt, byToken, TokenText, LabelText) = (null, [], null, null, null, true, string.Empty, string.Empty);
        SettleSignIn(GitSignInStage.Token);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Sends the pasted token to the server to be checked and lists the accounts it reaches. The token is cleared from
    /// this screen whether or not it works; the server holds it for a few minutes so an account can be chosen.
    /// </summary>
    public async Task CheckToken()
    {
        if (Host is not { } host || Busy || SignInStage is not GitSignInStage.Token)
        {
            return;
        }

        var token = TokenText.Trim();
        TokenText = string.Empty;

        if (token.Length == 0)
        {
            SignInSentence = PasteFirstWords;
            Changed();
            return;
        }

        Busy = true;
        SignInSentence = null;
        Changed();

        try
        {
            var checkedToken = await api.CheckGitToken(SpaceId, new(host.Kind, token));
            tokenAttempt = checkedToken.AttemptId;
            Found = checkedToken.Accounts;
            SettleSignIn(GitSignInStage.Done);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning("A git token could not be checked: {Failure}", exception.GetType().Name);
            SignInSentence = Failures.Sentence(exception);
        }
        finally
        {
            Busy = false;
            Changed();
        }
    }

    /// <summary>Stops waiting for the person to approve. Nothing was stored.</summary>
    public void CancelSignIn()
    {
        Close();
        CloseSignIn();
    }

    /// <summary>Takes the sign-in off the screen.</summary>
    public void CloseSignIn()
    {
        Close();
        (SignIn, Found, SignInSentence, tokenAttempt, byToken, TokenText, LabelText) = (null, [], null, null, false, string.Empty, string.Empty);
        SettleSignIn(GitSignInStage.None);
    }

    /// <summary>Connects one account a finished sign-in found. The sign-in stays, so another can be connected.</summary>
    public async Task Connect(GitSignInAccount account)
    {
        if ((SignIn?.AttemptId ?? tokenAttempt) is not { } attemptId || Busy)
        {
            return;
        }

        Busy = true;
        SignInSentence = null;
        Changed();

        try
        {
            var label = byToken && LabelText.Trim() is { Length: > 0 } named ? named : null;
            var connected = await api.ConnectGitAccount(SpaceId, new(attemptId, account.Id, label));
            Accounts = [.. Accounts.Where(existing => existing.Id != connected.Id), connected];
            Found = [.. Found.Select(found => found.Id == account.Id ? found with { Connected = true } : found)];
            Notice = $"{connected.Login} is connected. Choose the bots that may use it.";
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A git account could not be connected");
            SignInSentence = Failures.Sentence(exception);
        }
        finally
        {
            Busy = false;
            Changed();
        }
    }

    private string CodeRanOut => $"The code ran out before it was approved on {HostName}. Sign in again for a new one.";

    private string Refused => $"{HostName} did not sign you in. Sign in again to try once more.";

    // The server says when the code runs out; one pause past that, the screen stops asking and says so. A check that
    // does not reach the server is asked again: on a phone, the person approves in the browser while this app is in
    // the background, and a request it had open then is often dropped. The sign-in itself is still waiting there.
    private async Task Follow(GitSignInStarted started, CancellationToken stop)
    {
        string? lastProblem = null;

        while (true)
        {
            await Task.Delay(Pause(started), time, stop);
            if (time.GetUtcNow() > started.ExpiresAt + Pause(started))
            {
                EndSignIn(lastProblem ?? CodeRanOut);
                return;
            }

            GitSignInProgress progress;

            try
            {
                progress = await api.CheckGitSignIn(SpaceId, started.AttemptId, stop);
            }
            catch (Exception exception) when (Failures.IsUnreachable(exception) && !stop.IsCancellationRequested)
            {
                logger.LogInformation(exception, "A git sign-in check did not reach the server; it is asked again");
                lastProblem = Failures.Sentence(exception);
                ShowRetrying(RetryingWords);
                continue;
            }

            lastProblem = null;
            ShowRetrying(null);

            switch (progress.State)
            {
                case "done":
                    Found = progress.Accounts;
                    SettleSignIn(GitSignInStage.Done);
                    return;
                case "expired":
                    EndSignIn(progress.Problem ?? CodeRanOut);
                    return;
                case "refused":
                    EndSignIn(progress.Problem ?? Refused);
                    return;
            }
        }
    }

    private static TimeSpan Pause(GitSignInStarted started) =>
        TimeSpan.FromSeconds(Math.Max(started.IntervalSeconds, shortestPause.TotalSeconds));

    private void ShowRetrying(string? sentence)
    {
        if (SignInSentence != sentence)
        {
            SignInSentence = sentence;
            Changed();
        }
    }

    private void EndSignIn(string sentence)
    {
        SignInSentence = sentence;
        SettleSignIn(GitSignInStage.Ended);
    }

    private void SettleSignIn(GitSignInStage stage)
    {
        SignInStage = stage;
        Changed();
    }

    #endregion

    #region Disconnecting

    public void AskToDisconnect(GitAccountResponse account)
    {
        Disconnecting = account;
        DisconnectProblem = null;
        Changed();
    }

    public void KeepAccount()
    {
        Disconnecting = null;
        DisconnectProblem = null;
        Changed();
    }

    public async Task Disconnect()
    {
        if (Disconnecting is not { } account || Busy)
        {
            return;
        }

        Busy = true;
        DisconnectProblem = null;
        Changed();

        try
        {
            await api.DisconnectGitAccount(SpaceId, account.Id);
            Accounts = [.. Accounts.Where(existing => existing.Id != account.Id)];
            Found = [.. Found.Select(found => found.Login == account.Login ? found with { Connected = false } : found)];
            Disconnecting = null;
            Notice = $"{account.Login} is disconnected. No bot can use it.";
        }
        catch (DroverApiException absent) when (absent.StatusCode is HttpStatusCode.NotFound)
        {
            logger.LogInformation("A git account was already disconnected");
            Accounts = [.. Accounts.Where(existing => existing.Id != account.Id)];
            Disconnecting = null;
            Notice = $"{account.Login} is disconnected. No bot can use it.";
        }
        catch (DroverApiException notYours) when (notYours.StatusCode is HttpStatusCode.Forbidden)
        {
            logger.LogInformation("A git token private to another person was not disconnected");
            DisconnectProblem = GitWords.NotYours;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A git account could not be disconnected");
            DisconnectProblem = Failures.Sentence(exception);
        }
        finally
        {
            Busy = false;
            Changed();
        }
    }

    #endregion

    #region Seeing What a Token Reaches

    /// <summary>Opens the list of repositories a connected token reaches in its account, read from the host now.</summary>
    public void SeeReach(GitAccountResponse account)
    {
        Reaching = new(account);
        Notice = null;
        Changed();
        _ = LoadReach(Reaching);
    }

    public void StopSeeingReach()
    {
        Reaching = null;
        Changed();
    }

    public void FindInReach(string words)
    {
        Reaching?.Find(words);
        Changed();
    }

    public void ShowEarlierInReach()
    {
        Reaching?.Window.ShowEarlier();
        Changed();
    }

    public void ShowLaterInReach()
    {
        Reaching?.Window.ShowLater();
        Changed();
    }

    private async Task LoadReach(GitRepositoryList list)
    {
        list.Loading = true;
        list.Problem = null;
        Changed();

        try
        {
            list.Show(await api.ListGitRepositories(SpaceId, list.Account.Id));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The repositories a git token reaches could not be read");
            list.Problem = HostSentence(exception);
        }
        finally
        {
            list.Loading = false;
            Changed();
        }
    }

    #endregion

    #region Choosing Bots

    /// <summary>Opens the sheet for an account, with every bot of the space and what each may do now.</summary>
    public void ChooseBots(GitAccountResponse account)
    {
        Choosing = new(account, Bots);
        Notice = null;
        Changed();

        if (Choosing.NeedsRepositories)
        {
            _ = LoadRepositories(Choosing);
        }
    }

    public void StopChoosing()
    {
        Choosing = null;
        Changed();
    }

    /// <summary>Sets what one bot may do: <c>none</c>, <c>read</c> or <c>write</c>.</summary>
    public void SetAccess(Guid botId, string access)
    {
        if (Choosing?.For(botId) is not { } choice)
        {
            return;
        }

        choice.Access = access;
        Changed();
    }

    /// <summary>Gives a bot every repository, or only the ones chosen for it, and reads the account's repositories when they are needed.</summary>
    public void SetEvery(Guid botId, bool every)
    {
        if (Choosing is not { } draft || draft.For(botId) is not { } choice)
        {
            return;
        }

        choice.Every = every;
        Changed();

        if (draft.NeedsRepositories)
        {
            _ = LoadRepositories(draft);
        }
    }

    public void SetRepository(Guid botId, string name, bool chosen)
    {
        if (Choosing?.For(botId) is not { } choice)
        {
            return;
        }

        if (chosen)
        {
            choice.Chosen.Add(name);
        }
        else
        {
            choice.Chosen.Remove(name);
        }

        Changed();
    }

    public void Find(Guid botId, string words)
    {
        if (Choosing is not { } draft || draft.For(botId) is not { } choice)
        {
            return;
        }

        choice.Find(words, draft.Repositories ?? []);
        Changed();
    }

    public void ShowEarlier(Guid botId)
    {
        Choosing?.For(botId)?.Window.ShowEarlier();
        Changed();
    }

    public void ShowLater(Guid botId)
    {
        Choosing?.For(botId)?.Window.ShowLater();
        Changed();
    }

    /// <summary>Sends every bot that may use the account; a bot left out loses its access.</summary>
    public async Task SaveAccess()
    {
        if (Choosing is not { } draft || draft.Saving)
        {
            return;
        }

        if (draft.Missing() is { } bot)
        {
            draft.Problem = $"Choose at least one repository for {bot.BotName}, or give it every repository.";
            Changed();
            return;
        }

        draft.Saving = true;
        draft.Problem = null;
        Changed();

        try
        {
            var saved = await api.SetGitAccess(SpaceId, draft.Account.Id, draft.ToRequest());
            Accounts = [.. Accounts.Select(account => account.Id == saved.Id ? saved : account)];
            Choosing = null;
            Notice = saved.Bots.Count switch
            {
                0 => $"Saved. No bot may use {saved.Login}.",
                1 => $"Saved. 1 bot may use {saved.Login}.",
                var count => $"Saved. {count} bots may use {saved.Login}.",
            };
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The bots that may use a git account could not be saved");
            draft.Problem = Failures.Sentence(exception);
        }
        finally
        {
            draft.Saving = false;
            Changed();
        }
    }

    private async Task LoadRepositories(GitBotsDraft draft)
    {
        if (draft.Repositories is not null || draft.LoadingRepositories)
        {
            return;
        }

        draft.LoadingRepositories = true;
        draft.RepositoriesProblem = null;
        Changed();

        try
        {
            draft.Show(await api.ListGitRepositories(SpaceId, draft.Account.Id));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The repositories of a git account could not be read");
            draft.RepositoriesProblem = HostSentence(exception);
        }
        finally
        {
            draft.LoadingRepositories = false;
            Changed();
        }
    }

    /// <summary>
    /// The server's sentence when the host failed it (a bad gateway or an unavailable host carry the host's own words);
    /// otherwise the sentence any failure gets.
    /// </summary>
    private static string HostSentence(Exception exception) =>
        exception is DroverApiException { StatusCode: HttpStatusCode.BadGateway or HttpStatusCode.ServiceUnavailable } refused
            && !refused.Message.StartsWith("The server refused the request", StringComparison.Ordinal)
            ? refused.Message
            : Failures.Sentence(exception);

    #endregion

    #region Private Methods

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    private void Changed() => OnPropertyChanged(string.Empty);

    private static string? Https(string? address) =>
        Uri.TryCreate(address, UriKind.Absolute, out var parsed) && parsed.Scheme == Uri.UriSchemeHttps ? address : null;

    #endregion
}
