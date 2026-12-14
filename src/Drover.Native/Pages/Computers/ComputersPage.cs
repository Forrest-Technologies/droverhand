namespace Drover.Native.Pages;

/// <summary>
/// The person's own paired computers in this space. Its job: see which of your computers a bot can work on, and add or
/// remove one. Pairing opens a <see cref="Sheet"/> with the command built from the signed-in origin and a
/// <see cref="CopyButton"/>; removing acts at once with no confirmation dialog. On a desktop, this computer comes first,
/// in a card of its own: one button picks a folder and pairs it with no code, and its two switches are set there.
/// The same card holds this computer's screen, once the computer is paired: the switch that lets bots use it and what
/// that shares, why it cannot be used where it cannot, which bot is using which app with Pause, and the apps the
/// person always allows. The apps are one row for each app the person chose "Always allow" for on this computer.
/// Every computer's card says which bots may use it, with "Choose bots" for <see cref="ComputerBotsSheet"/>.
/// </summary>
public sealed class ComputersPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly ComputersViewModel model = Make<ComputersViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly Button addComputer = new()
    {
        Content = ComputersViewModel.AddComputerWords,
        Kind = ButtonKind.Primary,
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly StatusNote actionProblem = new() { Kind = NoteKind.Danger };

    private readonly StackPanel list = new() { Spacing = Tokens.Number("DvSpace3") };

    // On a desktop this computer has its card above, so no other computer is a line beside its button, not a state
    // that takes the screen's place.
    private readonly TextBlock othersEmpty = Styles.Text(ComputersViewModel.OtherEmptySentence, "DvTextSecondary");

    private readonly Sheet pairingSheet = new() { Title = ComputersViewModel.PairingSheetTitle };

    private readonly StackPanel pairingBody = new() { Spacing = Tokens.Number("DvSpace4") };

    private readonly ContentPresenter thisComputer = new();

    private readonly ComputerBotsSheet bots;

    private readonly Switch allowRoutines = new() { Label = ComputersViewModel.RoutinesSwitchWords };

    private readonly Switch allowShared = new() { Label = ComputersViewModel.SharedSwitchWords };

    private readonly Switch allowScreen = new() { Label = ComputersViewModel.ScreenSwitchWords };

    private readonly Switch takeOver = new() { Label = ComputersViewModel.TakeOverSwitchWords };

    private readonly Disclosure advanced = new() { Title = ComputersViewModel.AdvancedTitle };

    // What stands between the switch and a working screen, one line a check. It is one control for the life of the
    // page, so it stays open or closed as the person left it while its lines change.
    private readonly Disclosure checks = new() { Title = ScreenCheckPanel.Title, CopyLabel = ScreenCheckPanel.CopyDetailsWords };

    private string? checksShown;

    private bool checksFailing;

    // The switches under "Advanced", made once and kept: turning one never redraws the card, so the keyboard stays on it.
    private readonly Dictionary<ScreenFreedom, Switch> freedoms = [];

    // Pause becomes Resume in place, so the key that paused the bot is still on the button that resumes it.
    private readonly Button screenAction = new() { VerticalAlignment = VerticalAlignment.Center };

    private string? thisComputerShown;

    private string? noticeShown;

    private string? pairingShown;

    private bool updating;

    #endregion

    #region Constants

    // Under this width a check's state no longer fits beside its sentence.
    private const double NarrowCheckLine = 420;

    #endregion

    #region Constructors

    public ComputersPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = ComputersViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(ComputersViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(thisComputer);
        layout.Body.Add(notice);
        layout.Body.Add(ready);
        layout.Body.Add(pairingSheet);
        bots = new ComputerBotsSheet(model);
        layout.Body.Add(bots);

        AutomationProperties.SetName(addComputer, ComputersViewModel.AddComputerWords);
        AutomationProperties.SetAutomationId(addComputer, "AddComputerButton");
        addComputer.Click += async (_, _) => await model.AddComputer();

        // The switches live as long as the screen, so turning one keeps the focus on it while its card is drawn again.
        AutomationProperties.SetAutomationId(allowRoutines, "AllowRoutinesSwitch");
        AutomationProperties.SetAutomationId(allowShared, "AllowSharedSwitch");
        allowRoutines.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) =>
        {
            if (!updating && allowRoutines.Value != model.ThisComputer.AllowRoutines)
            {
                _ = model.SetAllowRoutines(allowRoutines.Value);
            }
        });
        allowShared.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) =>
        {
            if (!updating && allowShared.Value != model.ThisComputer.AllowShared)
            {
                _ = model.SetAllowShared(allowShared.Value);
            }
        });

        AutomationProperties.SetAutomationId(allowScreen, "AllowScreenSwitch");
        AutomationProperties.SetAutomationId(takeOver, "TakeOverSwitch");
        AutomationProperties.SetAutomationId(advanced, "ScreenAdvanced");
        AutomationProperties.SetAutomationId(checks, "ScreenCheckRows");
        checks.CopyText = () => model.ScreenDetails;
        AutomationProperties.SetAutomationId(screenAction, "ScreenPauseButton");
        allowScreen.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) =>
        {
            if (!updating && allowScreen.Value != model.Screen.Allowed)
            {
                _ = model.SetAllowScreen(allowScreen.Value);
            }
        });
        takeOver.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) =>
        {
            if (!updating && takeOver.Value != model.Screen.TakeOver)
            {
                _ = model.SetTakeOver(takeOver.Value);
            }
        });
        screenAction.Click += (_, _) =>
        {
            if (model.ScreenState is ScreenCardState.Paused)
            {
                model.ResumeScreen();
            }
            else
            {
                model.PauseScreen();
            }
        };

        ready.Children.Add(othersEmpty);
        ready.Children.Add(addComputer);
        ready.Children.Add(actionProblem);
        ready.Children.Add(list);

        pairingSheet.Body = PageParts.SheetBody(pairingBody);
        pairingSheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!pairingSheet.Open && !updating && model.PairingOpen)
            {
                var refresh = model.PairingCommand is not null || model.PairingExpired;
                model.ClosePairing();
                if (refresh && model.State is ProjectScreenState.Ready)
                {
                    _ = model.Load();
                }
            }
        });

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Computers · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private void Refresh()
    {
        updating = true;
        try
        {
            ShowThisComputer();
            ShowNotice();
            ShowReady();
            ShowPairing();
            bots.Show();
        }
        finally
        {
            updating = false;
        }
    }

    // The state that takes the screen's place is made once for each state, so its button keeps the focus.
    private void ShowNotice()
    {
        var state = model.State switch
        {
            ProjectScreenState.Loading => "loading",
            ProjectScreenState.Failed => $"failed:{model.LoadProblem}",
            ProjectScreenState.Ready when model.IsEmpty && !model.OffersThisComputer => "empty",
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
            "loading" => PageParts.Waiting(ComputersViewModel.LoadingWords),
            "empty" => Empty(),
            _ => Failed(),
        };
    }

    private void ShowReady()
    {
        var showingList = model.State is ProjectScreenState.Ready && (!model.IsEmpty || model.OffersThisComputer);
        ready.Shown(showingList);
        if (!showingList)
        {
            return;
        }

        othersEmpty.Shown(model.IsEmpty);
        addComputer.IsEnabled = !model.PairingLoading;
        // On a desktop the one primary action is this computer's own button.
        addComputer.Kind = model.OffersThisComputer ? ButtonKind.Quiet : ButtonKind.Primary;
        actionProblem.Show(model.ActionProblem);
        list.Fill([.. model.OtherComputers.Select(ComputerCard)]);
    }

    private void ShowThisComputer()
    {
        var showing = model.OffersThisComputer && model.State is ProjectScreenState.Ready;
        thisComputer.Shown(showing);
        if (!showing)
        {
            thisComputerShown = null;
            thisComputer.Content = null;
            return;
        }

        var here = model.ThisComputer;
        allowRoutines.Value = here.AllowRoutines;
        allowShared.Value = here.AllowShared;
        allowRoutines.IsEnabled = allowShared.IsEnabled = !here.Busy;
        allowScreen.Value = model.Screen.Allowed && model.CanAllowScreen;
        allowScreen.IsEnabled = model.CanAllowScreen;
        takeOver.Value = model.Screen.TakeOver;
        ShowFreedoms();
        ShowChecks();
        ShowScreenAction();

        var state = $"{here.Shared}|{here.Busy}|{here.Problem}|{model.ThisComputerStatus}|{model.ThisComputerRow?.BotsWords}|{string.Join('\n', here.Folders)}|{ScreenShown()}";
        if (state == thisComputerShown)
        {
            return;
        }

        thisComputerShown = state;
        foreach (var held in new FrameworkElement[] { allowRoutines, allowShared, allowScreen, takeOver, screenAction, advanced, checks })
        {
            (held.Parent as Panel)?.Children.Remove(held);
        }

        thisComputer.Content = PageParts.Card([.. DrawThisComputer(here)]);
    }

    private IEnumerable<UIElement> DrawThisComputer(ThisComputerState here)
    {
        yield return PageParts.CardTitle(ComputersViewModel.ThisComputerTitle);

        if (here.Problem is { } problem)
        {
            yield return new StatusNote { Kind = NoteKind.Danger, Text = problem };
        }

        if (here.Busy)
        {
            yield return PageParts.Waiting(ComputersViewModel.SettingUpWords);
            yield break;
        }

        if (!here.Shared)
        {
            yield return Styles.Text(ComputersViewModel.ThisComputerOffSentence, "DvTextParagraph");
            var start = new Button
            {
                Content = ComputersViewModel.LetBotsWorkWords,
                Kind = ButtonKind.Primary,
                HorizontalAlignment = HorizontalAlignment.Left,
            };
            AutomationProperties.SetName(start, ComputersViewModel.LetBotsWorkWords);
            AutomationProperties.SetAutomationId(start, "LetBotsWorkButton");
            start.Click += async (_, _) => await model.AddFolder();
            yield return start;
            yield return Styles.Text(ComputersViewModel.PairingPrivacyNotice, "DvTextSecondary");
            yield break;
        }

        if (model.ThisComputerStatus is { } status)
        {
            var words = Styles.Text(status, "DvTextLabel");
            words.WhenShownOrRethemed(() => words.Foreground = Tokens.Brush(words, status == ComputersViewModel.ConnectedWords ? "DvOk" : "DvText3"));
            yield return words;
        }

        if (here.Folders.Count == 0)
        {
            yield return Styles.Text(ComputersViewModel.NoFoldersWords, "DvTextSecondary");
        }

        foreach (var folder in here.Folders)
        {
            yield return FolderRow(folder);
        }

        yield return QuietAction(ComputersViewModel.AddFolderWords, () => _ = model.AddFolder());

        if (model.ThisComputerRow is { } row)
        {
            foreach (var part in BotsParts(row))
            {
                yield return part;
            }
        }

        yield return allowRoutines;
        yield return allowShared;
        yield return Styles.Text(ComputersViewModel.SwitchesSentence, "DvTextSecondary");
        yield return Styles.Text(ComputersViewModel.PairingPrivacyNotice, "DvTextSecondary");

        foreach (var part in DrawScreen())
        {
            yield return part;
        }

        var stop = new Button
        {
            Content = ComputersViewModel.StopSharingWords,
            Kind = ButtonKind.Danger,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        AutomationProperties.SetName(stop, ComputersViewModel.StopSharingWords);
        stop.Click += async (_, _) => await model.StopSharing();
        yield return stop;
    }

    // Everything the screen part of the card says, so the card is drawn again only when one of them changed.
    private string ScreenShown() =>
        $"{model.ScreenState}|{model.ScreenExplanation}|{model.ScreenCheckRows.Count > 0}|{model.ScreenActivity}|{model.ShowsTakeOver}|{string.Join('\n', model.AllowedApps.Select(app => $"{app.Id}\t{app.Name}"))}";

    private void ShowScreenAction()
    {
        var paused = model.ScreenState is ScreenCardState.Paused;
        screenAction.Content = paused ? ComputersViewModel.ResumeWords : ComputersViewModel.PauseWords;
        screenAction.Kind = paused ? ButtonKind.Quiet : ButtonKind.Primary;
        AutomationProperties.SetName(screenAction, paused ? ComputersViewModel.ResumeAccessibleName : ComputersViewModel.PauseAccessibleName);
    }

    private IEnumerable<UIElement> DrawScreen()
    {
        if (model.ScreenState is ScreenCardState.Hidden)
        {
            yield break;
        }

        yield return allowScreen;

        if (model.ScreenExplanation is { } explanation)
        {
            yield return Styles.Text(explanation, "DvTextSecondary");
        }

        if (model.ScreenCheckRows.Count > 0)
        {
            yield return checks;
        }

        if (model.ScreenActivity is { } activity)
        {
            yield return ScreenActivityRow(activity);
        }

        if (model.ShowsTakeOver)
        {
            yield return takeOver;
            yield return Styles.Text(ComputersViewModel.TakeOverSentence, "DvTextSecondary");
        }

        if (model.ScreenFreedoms.Count > 0)
        {
            yield return advanced;
        }

        if (model.AllowedApps.Count > 0)
        {
            var title = Styles.Text(ComputersViewModel.AlwaysAllowedTitle, "DvTextLabel");
            AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level3);
            yield return title;

            foreach (var app in model.AllowedApps)
            {
                yield return AppRow(app);
            }
        }
    }

    // The check panel: closed while every check passes, where its one line says so, and opened by the page when a
    // check stops passing, because that line is then what the person has to act on.
    private void ShowChecks()
    {
        var rows = model.ScreenCheckRows;
        var shown = $"{string.Join('\n', rows.Select(row => $"{row.Kind}\t{row.Finding}\t{row.Sentence}"))}|{model.CanTestScreen}|{model.Screen.SelfTest}";

        if (shown == checksShown)
        {
            return;
        }

        var failedBefore = checksFailing;
        checksShown = shown;
        checks.Summary = model.ScreenCheckSummary;

        if (rows.Count == 0)
        {
            checks.Body = null;
            checksFailing = false;
            return;
        }

        var failing = rows.Any(row => !row.Passed && !row.Waiting);
        var body = new StackPanel { Spacing = Tokens.Number("DvSpace3") };

        foreach (var row in rows)
        {
            body.Children.Add(CheckRow(row));
        }

        if (model.CanTestScreen || model.Screen.SelfTest is not ScreenSelfTest.NotRun)
        {
            var test = QuietAction(ScreenCheckPanel.TestWords, () => _ = model.TestScreen());
            test.IsEnabled = model.CanTestScreen;
            AutomationProperties.SetAutomationId(test, "ScreenTestStart");
            body.Children.Add(test);
        }

        if (model.ScreenTestResult is { } result)
        {
            var words = PageParts.Waiting(result);
            words.TextWrapping = TextWrapping.Wrap;
            AutomationProperties.SetAutomationId(words, "ScreenTestResult");

            // The sentence says how the test went; its color only repeats it.
            if (model.Screen.SelfTest is ScreenSelfTest.Passed or ScreenSelfTest.Failed)
            {
                var token = model.Screen.SelfTest is ScreenSelfTest.Passed ? "DvOk" : "DvWarn";
                words.WhenShownOrRethemed(() => words.Foreground = Tokens.Brush(words, token));
            }
            body.Children.Add(words);
        }

        checks.Body = body;

        if (failing && !failedBefore)
        {
            checks.Open = true;
        }

        checksFailing = failing;
    }

    // One check: what it found, in a sentence that wraps, its state as the one chip, and under them the button that
    // puts a failing check right.
    private StackPanel CheckRow(ScreenCheckRow row)
    {
        var line = new Grid { ColumnSpacing = Tokens.Number("DvSpace3"), RowSpacing = Tokens.Number("DvSpace1") };
        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        line.RowDefinitions.Add(new() { Height = GridLength.Auto });
        line.RowDefinitions.Add(new() { Height = GridLength.Auto });

        var sentence = Styles.Text(row.Sentence, "DvTextParagraph");
        sentence.TextWrapping = TextWrapping.Wrap;
        var state = new Badge
        {
            Text = row.Status,
            Kind = row.Passed ? BadgeKind.Ok : row.Waiting ? BadgeKind.Neutral : BadgeKind.Warn,
            VerticalAlignment = VerticalAlignment.Top,
        };
        line.Children.Add(sentence);
        line.Children.Add(state);

        // Beside the sentence where there is room for both; on a narrow card the state stands over the sentence, so
        // the sentence keeps the card's whole width.
        void Place()
        {
            var narrow = line.ActualWidth > 0 && line.ActualWidth < NarrowCheckLine;
            state.HorizontalAlignment = narrow ? HorizontalAlignment.Left : HorizontalAlignment.Right;
            Grid.SetColumn(state, narrow ? 0 : 1);
            Grid.SetRow(sentence, narrow ? 1 : 0);
            Grid.SetColumnSpan(sentence, narrow ? 2 : 1);
        }

        Place();
        line.SizeChanged += (_, _) => Place();

        var part = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        AutomationProperties.SetAutomationId(part, $"ScreenCheck{row.Kind}");
        AutomationProperties.SetName(part, $"{row.Sentence} {row.Status}");
        part.Children.Add(line);

        if (row.FixWords is { } fix)
        {
            var button = QuietAction(fix, () => _ = model.FixScreen(row.Fix));
            AutomationProperties.SetAutomationId(button, FixId(row.Fix));
            part.Children.Add(button);
        }

        return part;
    }

    // Each finding has a fix of its own, so no two lines carry the same button.
    private static string FixId(ScreenFix fix) => fix switch
    {
        ScreenFix.TryAgain => "ScreenFixTryAgain",
        ScreenFix.Restart => "ScreenFixRestart",
        ScreenFix.AccessibilitySettings => "ScreenFixAccessibilitySettings",
        ScreenFix.ScreenRecordingSettings => "ScreenFixScreenRecordingSettings",
        ScreenFix.TurnOnAccessibility => "ScreenFixTurnOnAccessibility",
        _ => "ScreenFix",
    };

    // The switches a person seldom needs, folded away: each lets bots work faster and says what that risks. Closed,
    // the fold says whether every safeguard is on.
    private void ShowFreedoms()
    {
        var rows = model.ScreenFreedoms;

        if (rows.Count == 0)
        {
            return;
        }

        if (freedoms.Count == 0)
        {
            advanced.Body = Freedoms(rows);
        }

        foreach (var row in rows)
        {
            freedoms[row.Freedom].Value = row.On;
        }

        advanced.Summary = model.ScreenFreedomsSummary;
    }

    private StackPanel Freedoms(IReadOnlyList<ScreenFreedomRow> rows)
    {
        var body = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        body.Children.Add(Styles.Text(ComputersViewModel.FreedomsSentence, "DvTextSecondary"));

        foreach (var row in rows)
        {
            var freedom = new Switch { Label = row.Label, Value = row.On };
            AutomationProperties.SetAutomationId(freedom, $"ScreenFreedom{row.Freedom}");
            AutomationProperties.SetHelpText(freedom, row.Risk);
            freedom.RegisterPropertyChangedCallback(Switch.ValueProperty, (_, _) =>
            {
                if (!updating && freedom.Value != (model.Screen.Freedoms?.Contains(row.Freedom) ?? false))
                {
                    _ = model.SetScreenFreedom(row.Freedom, freedom.Value);
                }
            });
            freedoms[row.Freedom] = freedom;
            body.Children.Add(freedom);
            body.Children.Add(Styles.Text(row.Risk, "DvTextSecondary"));
        }

        return body;
    }

    // The state is said in words; its color only repeats it: a bot at work, or stopped by the person.
    private Grid ScreenActivityRow(string activity)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var words = Styles.Text(activity, "DvTextLabel");
        words.TextWrapping = TextWrapping.Wrap;
        words.VerticalAlignment = VerticalAlignment.Center;
        var token = model.ScreenState is ScreenCardState.Paused ? "DvWarn" : "DvIon";
        words.WhenShownOrRethemed(() => words.Foreground = Tokens.Brush(words, token));
        AutomationProperties.SetLiveSetting(words, AutomationLiveSetting.Polite);
        AutomationProperties.SetAutomationId(words, "ScreenActivity");

        Grid.SetColumn(screenAction, 1);
        row.Children.Add(words);
        row.Children.Add(screenAction);
        return row;
    }

    private Grid AppRow(AllowedScreenApp app)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var name = Styles.Text(app.Name, "DvTextParagraph");
        name.TextWrapping = TextWrapping.Wrap;
        name.VerticalAlignment = VerticalAlignment.Center;

        var remove = QuietAction(ComputersViewModel.RemoveWords, () => model.RemoveAllowedApp(app.Id));
        AutomationProperties.SetName(remove, ComputersViewModel.RemoveAppAccessibleName(app.Name));
        Grid.SetColumn(remove, 1);

        row.Children.Add(name);
        row.Children.Add(remove);
        return row;
    }

    private Grid FolderRow(string folder)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var path = Styles.Text(folder, "DvTextMono");
        path.TextWrapping = TextWrapping.Wrap;
        path.VerticalAlignment = VerticalAlignment.Center;

        var remove = QuietAction(ComputersViewModel.RemoveWords, () => _ = model.RemoveFolder(folder));
        AutomationProperties.SetName(remove, ComputersViewModel.RemoveFolderAccessibleName(folder));
        Grid.SetColumn(remove, 1);

        row.Children.Add(path);
        row.Children.Add(remove);
        return row;
    }

    private void ShowPairing()
    {
        if (!model.PairingOpen)
        {
            pairingShown = null;
            pairingBody.Children.Clear();
            pairingSheet.Open = false;
            return;
        }

        var state = model.PairingLoading
            ? "loading"
            : model.PairingProblem is { } problem
                ? $"problem:{problem}"
                : model.PairingExpired
                    ? "expired"
                    : model.PairingCommand is { } command
                        ? $"command:{command}"
                        : "empty";

        if (state != pairingShown)
        {
            pairingShown = state;
            pairingBody.Fill(DrawPairing());
        }

        pairingSheet.Open = true;
    }

    private IEnumerable<UIElement> DrawPairing()
    {
        if (model.PairingLoading)
        {
            yield return PageParts.Waiting(ComputersViewModel.PairingLoadingWords);
            yield break;
        }

        if (model.PairingProblem is { } problem)
        {
            yield return new StatusNote { Kind = NoteKind.Danger, Text = problem };
            yield return QuietAction(ComputersViewModel.TryAgainWords, () => _ = model.AddComputer());
            yield break;
        }

        if (model.PairingExpired)
        {
            yield return new StatusNote { Kind = NoteKind.Info, Text = ComputersViewModel.PairingExpiredSentence };
            yield return QuietAction(ComputersViewModel.AddComputerWords, () => _ = model.AddComputer());
            yield break;
        }

        if (model.PairingCommand is { } command)
        {
            yield return CommandFrame(command);
            yield return Styles.Text(ComputersViewModel.PairingInstructions, "DvTextParagraph");
            yield return Styles.Text(ComputersViewModel.PairingPrivacyNotice, "DvTextSecondary");
        }
    }

    private Facet CommandFrame(string command)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var words = Styles.Text(command, "DvTextMono");
        words.TextWrapping = TextWrapping.Wrap;
        words.IsTextSelectionEnabled = true;
        words.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetName(words, ComputersViewModel.CommandAccessibleName(command));

        var copy = new CopyButton
        {
            Label = ComputersViewModel.CopyCommandLabel,
            Text = () => model.PairingCommand ?? string.Empty,
            VerticalAlignment = VerticalAlignment.Top,
        };
        AutomationProperties.SetAutomationId(copy, "CopyPairingCommand");
        Grid.SetColumn(copy, 1);

        row.Children.Add(words);
        row.Children.Add(copy);

        var frame = new Facet { Padding = new(Tokens.Number("DvSpace3")) };
        frame.Children.Add(row);
        return frame;
    }

    private EmptyState Empty()
    {
        var empty = new EmptyState
        {
            Cause = ComputersViewModel.EmptySentence,
            ActionLabel = ComputersViewModel.AddComputerWords,
        };
        AutomationProperties.SetAutomationId(empty, "ComputersEmptyState");
        empty.Action += async (_, _) => await model.AddComputer();
        return empty;
    }

    private EmptyState Failed()
    {
        var hasDetail = !string.IsNullOrWhiteSpace(model.LoadProblem)
            && !string.Equals(model.LoadProblem, ComputersViewModel.LoadFailedSentence, StringComparison.Ordinal);
        var failed = new EmptyState
        {
            Title = hasDetail ? ComputersViewModel.LoadFailedSentence : null,
            Cause = hasDetail ? model.LoadProblem! : ComputersViewModel.LoadFailedSentence,
            ActionLabel = ComputersViewModel.TryAgainWords,
        };
        AutomationProperties.SetAutomationId(failed, "ComputersFailedState");
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    private Facet ComputerCard(ComputerRow row)
    {
        var name = PageParts.CardTitle(row.Name);

        var heading = new FlexPanel
        {
            Gap = Tokens.Number("DvSpace2"),
            RowGap = Tokens.Number("DvSpace1"),
            Justify = FlexJustify.SpaceBetween,
        };
        heading.Children.Add(name);
        heading.Children.Add(new Badge
        {
            Text = row.StatusText,
            Kind = row.Connected ? BadgeKind.Ok : BadgeKind.Neutral,
            Wraps = true,
        });

        var folders = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        if (row.Folders.Count == 0)
        {
            folders.Children.Add(Styles.Text(ComputersViewModel.NoFoldersWords, "DvTextSecondary"));
        }
        else
        {
            foreach (var folder in row.Folders)
            {
                var path = Styles.Text(folder, "DvTextMono");
                path.TextWrapping = TextWrapping.Wrap;
                folders.Children.Add(path);
            }
        }

        List<UIElement> parts = [heading];
        if (row.OffersFolders)
        {
            parts.Add(folders);
        }

        if (row.ScreenWords is { } screenWords)
        {
            parts.Add(Styles.Text(screenWords, "DvTextSecondary"));
        }

        // Offering the screen or allowing the browser is not enough: no bot gets those tools on its own.
        if (row.ScreenWords is ComputersViewModel.OffersScreenWords || row.Platform is "chromium")
        {
            var sentence = row.Platform is "chromium"
                ? ComputersViewModel.BrowserToolsSentence
                : ComputersViewModel.ScreenToolsSentence;
            var tools = Styles.Text(sentence, "DvTextSecondary");
            tools.TextWrapping = TextWrapping.Wrap;
            parts.Add(tools);
            parts.Add(new Link { Text = ComputersViewModel.OpenBotsWords, Address = ComputersViewModel.BotsAddress, MinHeight = Targets.Minimum });
        }

        if (row.Allowances.Count > 0)
        {
            var badges = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
            foreach (var allowance in row.Allowances)
            {
                badges.Children.Add(new Badge { Text = allowance, Kind = BadgeKind.Neutral, Wraps = true });
            }

            parts.Add(badges);
        }

        var remove = new Button
        {
            Content = ComputersViewModel.RemoveWords,
            Kind = ButtonKind.Danger,
            HorizontalAlignment = HorizontalAlignment.Left,
            IsEnabled = !model.IsRemoving(row.Id),
        };
        AutomationProperties.SetName(remove, row.RemoveLabel);
        remove.Click += async (_, _) => await model.Remove(row.Id);
        parts.AddRange(BotsParts(row, remove));

        return PageParts.Card([.. parts]);
    }

    // Which bots may use the computer in one line, and the button that changes it.
    private IEnumerable<UIElement> BotsParts(ComputerRow row, Button? remove = null)
    {
        var words = Styles.Text(row.BotsWords, "DvTextSecondary");
        words.TextWrapping = TextWrapping.Wrap;
        yield return words;
        var choose = QuietAction(ComputersViewModel.ChooseBotsWords, () => _ = model.OpenBots(row.Id));
        AutomationProperties.SetName(choose, row.ChooseBotsLabel);
        yield return remove is null ? choose : PageParts.Row(choose, remove);
    }

    private static Button QuietAction(string label, Action act)
    {
        var button = new Button
        {
            Content = label,
            Kind = ButtonKind.Quiet,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        AutomationProperties.SetName(button, label);
        button.Click += (_, _) => act();
        return button;
    }

    #endregion
}
