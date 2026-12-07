namespace Drover.Native.Pages;

/// <summary>
/// The git screen below its header, drawn from a <see cref="GitViewModel"/>: one state at a time (loading, failed, not
/// permitted, not set up by the operator, first run), the sign-in with its code while it runs, a card for each
/// connected account, the sheet that chooses which bots may use an account, and the dialog that confirms a disconnect.
/// The sheet keeps its controls while it is open, so a filter being typed keeps its focus.
/// </summary>
internal sealed class GitView : StackPanel
{
    #region Private Fields

    private static readonly ILogger logger = Log.For<GitView>();

    private readonly GitViewModel model;

    private readonly StatusNote notice = new() { Kind = NoteKind.Ok };

    private readonly StackPanel content = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly Sheet sheet = new();

    private readonly StackPanel sheetBody = new() { Spacing = Tokens.Number("DvSpace5") };

    private readonly StatusNote sheetProblem = new() { Kind = NoteKind.Danger };

    private readonly Button cancelChoice;

    private readonly Button saveChoice;

    private readonly Sheet reachSheet = new();

    private readonly StatusNote reachProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock reachLoading = PageParts.Waiting("Asking the host what this token reaches.");

    private readonly TextBlock reachCount = BotParts.Hint();

    private readonly Field reachFind = new();

    private readonly Button reachEarlier;

    private readonly StackPanel reachList = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly Button reachLater;

    private readonly TextBlock reachNoMatch = BotParts.Hint();

    private readonly Dialog disconnectDialog = new();

    private readonly TextBlock disconnectBody = Styles.Text(string.Empty);

    private readonly StatusNote disconnectProblem = new() { Kind = NoteKind.Danger };

    private readonly Button keepAccount;

    private readonly Button disconnect;

    private readonly Dictionary<Guid, BotRows> rows = [];

    private GitBotsDraft? drawn;

    private GitRepositoryList? reachDrawn;

    private GitSignInStage shownStage;

    private bool updating;

    #endregion

    #region Constructors

    public GitView(GitViewModel model)
    {
        this.model = model;
        Spacing = Tokens.Number("DvSpace4");

        cancelChoice = BotParts.Action(GitViewModel.CancelWords, model.StopChoosing);
        saveChoice = BotParts.Action(GitViewModel.SaveWords, () => _ = Run(model.SaveAccess), ButtonKind.Primary);
        sheet.Body = PageParts.SheetBody(sheetBody, sheetProblem);
        sheet.Actions = PageParts.Row(cancelChoice, saveChoice);
        sheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!sheet.Open && !updating && model.Choosing is not null)
            {
                model.StopChoosing();
            }
        });

        reachFind.OnChanged(() => updating, value => model.FindInReach(value));
        reachEarlier = BotParts.Action("Show earlier repositories", model.ShowEarlierInReach);
        reachLater = BotParts.Action("Show more repositories", model.ShowLaterInReach);
        reachSheet.Body = PageParts.SheetBody(reachProblem, reachLoading, reachCount, reachFind, reachEarlier, reachList, reachLater, reachNoMatch);
        reachSheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!reachSheet.Open && !updating && model.Reaching is not null)
            {
                model.StopSeeingReach();
            }
        });

        keepAccount = BotParts.Action(GitViewModel.KeepWords, model.KeepAccount);
        disconnect = BotParts.Action(GitViewModel.DisconnectWords, () => _ = Run(model.Disconnect), ButtonKind.Danger);
        disconnectDialog.Body = PageParts.Column(disconnectBody, disconnectProblem);
        disconnectDialog.Actions = PageParts.Row(keepAccount, disconnect);
        disconnectDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!disconnectDialog.Open && !updating && model.Disconnecting is not null)
            {
                model.KeepAccount();
            }
        });

        Children.Add(notice);
        Children.Add(content);
        Children.Add(sheet);
        Children.Add(reachSheet);
        Children.Add(disconnectDialog);
        model.PropertyChanged += (_, _) => Refresh();
        Refresh();
    }

    #endregion

    #region Drawing

    private void Refresh()
    {
        updating = true;
        try
        {
            notice.Show(model.Notice);
            content.Fill(Draw());
            UpdateSheet();
            UpdateReach();
            UpdateDisconnect();
        }
        finally
        {
            updating = false;
        }

        FocusOnNewStage();
    }

    private IEnumerable<UIElement> Draw()
    {
        switch (model.State)
        {
            case GitScreenState.Loading:
                yield return PageParts.Waiting(GitViewModel.LoadingWords);
                yield break;
            case GitScreenState.Failed:
                var failed = new EmptyState { Title = GitViewModel.FailedTitle, Cause = model.LoadProblem ?? string.Empty, ActionLabel = GitViewModel.TryAgainWords };
                failed.Action += async (_, _) => await model.Load();
                yield return failed;
                yield break;
            case GitScreenState.NotPermitted:
                yield return Styles.Text(GitViewModel.NotPermittedWords, "DvTextSecondary");
                yield break;
            case GitScreenState.NotSetUp:
                yield return new EmptyState
                {
                    Title = model.NotSetUpTitle,
                    Cause = model.SetupProblem ?? string.Empty,
                    ActionLabel = GitViewModel.GuideWords,
                    ActionHref = GitViewModel.SetupGuide,
                };
                yield break;
        }

        if (model.IsFirstRun)
        {
            var empty = new EmptyState { Title = model.EmptyTitle, Cause = model.EmptyCause, ActionLabel = model.ConnectHostWords };
            AutomationProperties.SetAutomationId(empty, "GitFirstRun");
            empty.Action += async (_, _) => await model.Begin();
            yield return empty;

            if (model.AppReady && model.AcceptsTokens)
            {
                yield return UseToken();
            }

            yield break;
        }

        if (model.SignInStage is not GitSignInStage.None)
        {
            yield return SignIn();
        }
        else if (model.AcceptsTokens && model.CanManage)
        {
            yield return UseToken();
        }

        foreach (var account in model.Accounts)
        {
            yield return Account(account);
        }
    }

    #endregion

    #region Sign-in

    private Facet SignIn() => model.SignInStage switch
    {
        GitSignInStage.Starting => PageParts.Card(PageParts.Waiting($"Asking {model.HostName} for a code.")),
        GitSignInStage.Waiting => PageParts.Card(Waiting()),
        GitSignInStage.Done => PageParts.Card(Found()),
        GitSignInStage.Token => PageParts.Card(Token()),
        _ => PageParts.Card(Ended()),
    };

    // Offered beside the sign-in with a code, for an account whose owner has not installed this server's app.
    private Button UseToken()
    {
        var use = BotParts.Action(model.TokenWords, () => _ = Run(model.OpenToken));
        use.IsEnabled = !model.Busy;
        AutomationProperties.SetAutomationId(use, "UseGitToken");
        return use;
    }

    private StackPanel Token()
    {
        var token = PageParts.Field(GitViewModel.TokenFieldName, model.TokenText, value => model.TokenText = value, "password", GitViewModel.TokenHint, model.Busy);
        AutomationProperties.SetAutomationId(token, "GitTokenField");
        var name = PageParts.Field(GitViewModel.LabelFieldName, model.LabelText, value => model.LabelText = value, "text", GitViewModel.LabelHint, model.Busy);
        AutomationProperties.SetAutomationId(name, "GitTokenName");
        var check = BotParts.Action(GitViewModel.CheckTokenWords, () => _ = Run(model.CheckToken), ButtonKind.Primary);
        check.IsEnabled = !model.Busy;
        var column = PageParts.Column(
            new StatusNote { Text = GitViewModel.TokenHelpWords, Kind = NoteKind.Info },
            new StatusNote { Text = model.TokenOwnerWords, Kind = NoteKind.Info },
            token,
            name);

        if (model.SignInSentence is { } problem)
        {
            column.Children.Add(new StatusNote { Text = problem, Kind = NoteKind.Danger });
        }

        column.Children.Add(PageParts.Row(check, BotParts.Action(GitViewModel.CancelWords, model.CloseSignIn)));
        return column;
    }

    private StackPanel Waiting()
    {
        var code = Styles.Text(model.Code, "DvTextH2");
        code.FontFamily = Tokens.FontMono;
        code.IsTextSelectionEnabled = true;
        code.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetName(code, $"{GitViewModel.CodeName}: {model.Code}");
        var copy = new CopyButton { Label = GitViewModel.CopyCodeWords, Text = () => model.Code ?? string.Empty, VerticalAlignment = VerticalAlignment.Center };
        AutomationProperties.SetAutomationId(copy, "GitCopyCode");
        var codeRow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        codeRow.Children.Add(code);
        codeRow.Children.Add(copy);

        var column = PageParts.Column(Styles.Text(model.EnterCodeWords), codeRow);
        if (model.CodePage is { } page)
        {
            var open = new Link { Text = model.OpenHostWords, Address = page, OpensBeside = true, MinHeight = Targets.Minimum };
            AutomationProperties.SetName(open, model.OpenHostWords);
            column.Children.Add(open);
        }

        column.Children.Add(new StatusNote { Text = GitViewModel.WaitingWords, Kind = NoteKind.Info });
        if (model.SignInSentence is { } retrying)
        {
            column.Children.Add(new StatusNote { Text = retrying, Kind = NoteKind.Info });
        }

        column.Children.Add(BotParts.Action(GitViewModel.CancelWords, model.CancelSignIn));
        return column;
    }

    private StackPanel Found()
    {
        var column = PageParts.Column(new StatusNote { Text = model.FoundWords, Kind = model.Found.Count == 0 ? NoteKind.Info : NoteKind.Ok });

        foreach (var account in model.Found)
        {
            column.Children.Add(FoundRow(account));
        }

        if (model.SignInSentence is { } problem)
        {
            column.Children.Add(new StatusNote { Text = problem, Kind = NoteKind.Danger });
        }

        var actions = PageParts.Row();
        if (model.Found.Count == 0)
        {
            if (!model.ByToken && model.InstallAddress is { } install)
            {
                var add = new Link { Text = model.AddAppWords, Address = install, OpensBeside = true, MinHeight = Targets.Minimum };
                AutomationProperties.SetName(add, model.AddAppWords);
                actions.Children.Add(add);
            }

            actions.Children.Add(model.ByToken
                ? BotParts.Action(GitViewModel.UseAnotherTokenWords, () => _ = Run(model.OpenToken))
                : BotParts.Action(GitViewModel.SignInAgainWords, () => _ = Run(model.StartSignIn)));
        }

        actions.Children.Add(BotParts.Action(GitViewModel.CloseSignInWords, model.CloseSignIn));
        column.Children.Add(actions);
        return column;
    }

    private FlowPanel FoundRow(GitSignInAccount account)
    {
        var login = BotParts.Mono(account.Login);
        login.VerticalAlignment = VerticalAlignment.Center;
        var kind = BotParts.Hint(GitViewModel.KindWords(account.Kind));
        kind.VerticalAlignment = VerticalAlignment.Center;
        var row = PageParts.Row(login, kind);

        if (account.Connected)
        {
            row.Children.Add(new Badge { Text = GitViewModel.ConnectedWords, Kind = BadgeKind.Ok, VerticalAlignment = VerticalAlignment.Center });
        }
        else
        {
            var connect = BotParts.Action(GitViewModel.ConnectAccountWords(account), () => _ = Run(() => model.Connect(account)));
            connect.IsEnabled = !model.Busy;
            AutomationProperties.SetName(connect, GitViewModel.ConnectAccountWords(account));
            row.Children.Add(connect);
        }

        return row;
    }

    private StackPanel Ended() => PageParts.Column(
        new StatusNote { Text = model.SignInSentence, Kind = NoteKind.Danger },
        PageParts.Row(
            BotParts.Action(GitViewModel.SignInAgainWords, () => _ = Run(model.StartSignIn)),
            BotParts.Action(GitViewModel.CloseSignInWords, model.CloseSignIn)));

    // A new state of the sign-in takes the keyboard to its first control, as the button that started it is gone.
    private void FocusOnNewStage()
    {
        if (model.SignInStage == shownStage)
        {
            return;
        }

        shownStage = model.SignInStage;
        if (shownStage is GitSignInStage.None or GitSignInStage.Starting)
        {
            return;
        }

        DispatcherQueue?.TryEnqueue(() =>
        {
            var first = Descendants(content).OfType<Control>().FirstOrDefault(control => control.IsTabStop && control.IsEnabled);
            first?.Focus(FocusState.Programmatic);
        });
    }

    private static IEnumerable<DependencyObject> Descendants(DependencyObject parent)
    {
        for (var index = 0; index < VisualTreeHelper.GetChildrenCount(parent); index++)
        {
            var child = VisualTreeHelper.GetChild(parent, index);
            yield return child;
            foreach (var deeper in Descendants(child))
            {
                yield return deeper;
            }
        }
    }

    #endregion

    #region Accounts

    private Facet Account(GitAccountResponse account)
    {
        var login = PageParts.CardTitle(account.Login);
        login.FontFamily = Tokens.FontMono;
        var lines = PageParts.Column();
        lines.Spacing = Tokens.Number("DvSpace1");
        if (account.Bots.Count == 0)
        {
            lines.Children.Add(BotParts.Hint(GitViewModel.NoBotUsesWords));
        }

        foreach (var bot in account.Bots)
        {
            lines.Children.Add(Styles.Text(GitViewModel.BotLine(account, bot)));
        }

        var choose = BotParts.Action(GitViewModel.ChooseBotsWords, () => model.ChooseBots(account));
        choose.IsEnabled = !model.Busy;
        AutomationProperties.SetName(choose, GitViewModel.ChooseBotsName(account));
        var more = new Menu
        {
            Label = "More",
            AccessibleLabel = GitViewModel.MoreName(account),
            TriggerIcon = IconName.More,
            ShowTriggerLabel = false,
        };
        if (account.UsesPersonalAccess)
        {
            more.Items.Add(PageParts.MenuEntry(GitViewModel.SeeReachItemWords(account), () => model.SeeReach(account), !model.Busy));
        }

        more.Items.Add(PageParts.MenuEntry(GitViewModel.DisconnectItemWords(account), () => model.AskToDisconnect(account), !model.Busy));

        return PageParts.Card(login, BotParts.Hint(model.Facts(account)), lines, PageParts.Row(choose, more));
    }

    private void UpdateReach()
    {
        var list = model.Reaching;

        if (list is not null)
        {
            reachSheet.Title = list.Title;
            reachProblem.Show(list.Problem);
            reachLoading.Shown(list.Loading);
            var listed = list.Repositories is not null;
            reachCount.Shown(listed);
            reachCount.Show(list.CountWords);
            reachFind.Label = list.FindName;
            reachFind.Shown(listed && list.Repositories!.Count > 0);
            reachFind.Show(list.Filter);
            reachEarlier.Shown(listed && list.Window.Earlier > 0);
            reachLater.Shown(listed && list.Window.Later > 0);
            reachNoMatch.Shown(listed && list.Matching.Count == 0 && list.Filter.Trim().Length > 0);
            reachNoMatch.Show(list.NoMatchWords);

            if (list != reachDrawn || listed)
            {
                reachList.Fill([.. list.Window.Shown.Select(repository => (UIElement)Styles.Text(GitBotChoice.RepositoryName(repository)))]);
            }
        }
        else
        {
            reachList.Children.Clear();
        }

        reachDrawn = list;
        reachSheet.Open = list is not null;
    }

    private void UpdateDisconnect()
    {
        disconnectDialog.Title = model.DisconnectTitle;
        disconnectBody.Show(model.DisconnectBody);
        disconnectProblem.Show(model.DisconnectProblem);
        keepAccount.IsEnabled = disconnect.IsEnabled = !model.Busy;
        disconnectDialog.Open = model.Disconnecting is not null;
    }

    #endregion

    #region Choosing Bots

    private void UpdateSheet()
    {
        var draft = model.Choosing;
        if (draft != drawn)
        {
            drawn = draft;
            rows.Clear();
            sheetBody.Children.Clear();
            if (draft is not null)
            {
                sheet.Title = model.ChooseTitle;
                if (draft.Choices.Count == 0)
                {
                    sheetBody.Children.Add(Styles.Text(GitViewModel.NoBotsWords, "DvTextSecondary"));
                }

                foreach (var choice in draft.Choices)
                {
                    var made = new BotRows(this, choice);
                    rows[choice.BotId] = made;
                    sheetBody.Children.Add(made.Group);
                }
            }
        }

        if (draft is not null)
        {
            foreach (var choice in draft.Choices)
            {
                rows[choice.BotId].Update(draft, choice);
            }

            sheetProblem.Show(draft.Problem);
            cancelChoice.IsEnabled = saveChoice.IsEnabled = !draft.Saving;
        }

        sheet.Open = draft is not null;
    }

    private async Task Run(Func<Task> work)
    {
        try
        {
            await work();
        }
        catch (Exception exception)
        {
            logger.LogError(exception, "An action on the git screen failed");
        }
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// One bot in the sheet: how much it may do, which repositories, and the repositories to choose from, a page of
    /// them at a time.
    /// </summary>
    private sealed class BotRows
    {
        #region Private Fields

        private readonly GitView view;

        private readonly Guid botId;

        private readonly SegmentedControl level;

        private readonly TextBlock meaning = BotParts.Hint();

        private readonly SegmentedControl reach;

        private readonly StackPanel picker = new() { Spacing = Tokens.Number("DvSpace2") };

        private readonly TextBlock chosen = BotParts.Hint();

        private readonly StatusNote repositoriesProblem = new() { Kind = NoteKind.Danger };

        private readonly TextBlock loading = PageParts.Waiting("Loading the repositories.");

        private readonly Field find;

        private readonly Button earlier;

        private readonly StackPanel list = new();

        private readonly Button later;

        private readonly TextBlock noMatch = BotParts.Hint();

        private readonly Dictionary<string, CheckItem> boxes = [];

        #endregion

        #region Constructors

        public BotRows(GitView view, GitBotChoice choice)
        {
            this.view = view;
            botId = choice.BotId;
            var model = view.model;
            level = new SegmentedControl { Label = choice.LevelName, Options = choice.Options }
                .OnChanged(Quiet, value => model.SetAccess(botId, value));
            reach = new SegmentedControl { Label = choice.ReachName, Options = GitBotChoice.Reaches }
                .OnChanged(Quiet, value => model.SetEvery(botId, value is not "chosen"));
            find = new Field { Label = choice.FindName }.OnChanged(Quiet, value => model.Find(botId, value));
            earlier = BotParts.Action(choice.EarlierWords, () => model.ShowEarlier(botId));
            later = BotParts.Action(choice.LaterWords, () => model.ShowLater(botId));
            picker.Children.Add(chosen);
            picker.Children.Add(repositoriesProblem);
            picker.Children.Add(loading);
            picker.Children.Add(find);
            picker.Children.Add(earlier);
            picker.Children.Add(list);
            picker.Children.Add(later);
            picker.Children.Add(noMatch);

            var name = PageParts.CardTitle(choice.BotName);
            AutomationProperties.SetAccessibilityView(name, AccessibilityView.Raw);
            Group = BotParts.Column("DvSpace2", name, level, meaning, reach, picker);
        }

        #endregion

        #region Properties

        public StackPanel Group { get; }

        #endregion

        #region Public Methods

        public void Update(GitBotsDraft draft, GitBotChoice choice)
        {
            level.Show(choice.Options, choice.Access);
            level.Disabled = draft.Saving;
            meaning.Show(choice.Meaning);
            reach.Shown(!choice.ByToken && choice.Access is not GitBotChoice.None);
            reach.Show(GitBotChoice.Reaches, choice.Every ? "every" : "chosen");
            reach.Disabled = draft.Saving;
            picker.Shown(choice.ChoosesRepositories);
            if (!choice.ChoosesRepositories)
            {
                return;
            }

            chosen.Show(choice.ChosenWords);
            repositoriesProblem.Show(draft.RepositoriesProblem);
            loading.Shown(draft.LoadingRepositories);
            var listed = draft.Repositories is not null;
            find.Shown(listed);
            find.Show(choice.Filter);
            earlier.Shown(listed && choice.Window.Earlier > 0);
            later.Shown(listed && choice.Window.Later > 0);
            noMatch.Shown(listed && choice.Matching.Count == 0 && choice.Filter.Trim().Length > 0);
            noMatch.Show(choice.NoMatchWords);
            ShowPage(choice, draft.Saving);
        }

        #endregion

        #region Private Methods

        private bool Quiet() => view.updating;

        // Only the page of the window is drawn; a box is kept by its repository's name while it is on the page.
        private void ShowPage(GitBotChoice choice, bool saving)
        {
            List<UIElement> shown = [];
            foreach (var repository in choice.Window.Shown)
            {
                if (!boxes.TryGetValue(repository.Name, out var box))
                {
                    box = new CheckItem(repository.Name, machine: true);
                    AutomationProperties.SetName(box, GitBotChoice.RepositoryName(repository));
                    var name = repository.Name;
                    box.Changed += ticked => view.model.SetRepository(botId, name, ticked);
                    boxes[repository.Name] = box;
                }

                box.Show(choice.Chosen.Contains(repository.Name));
                box.IsEnabled = !saving;
                shown.Add(box);
            }

            foreach (var gone in boxes.Keys.Where(name => !choice.Window.Shown.Any(repository => repository.Name == name)).ToList())
            {
                boxes.Remove(gone);
            }

            if (!list.Children.SequenceEqual(shown))
            {
                list.Fill(shown);
            }
        }

        #endregion
    }

    #endregion
}
