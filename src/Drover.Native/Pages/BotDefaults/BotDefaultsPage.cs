namespace Drover.Native.Pages;

/// <summary>
/// Bot defaults. Its job: let an owner or admin choose what every new bot in the space starts with, and push one
/// default to the bots already there after seeing exactly which bots change. One card per setting, each with its own
/// "Apply to all bots" and the list it opens; one save. Members read the same page with the controls off.
/// </summary>
public sealed class BotDefaultsPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly BotDefaultsViewModel model = Make<BotDefaultsViewModel>();

    private readonly ContentPresenter notice = new();

    private readonly StackPanel ready = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly TextBlock memberNote = Styles.Text(BotDefaultsViewModel.MemberNote, "DvTextSecondary");

    private readonly Select modelChoice = new() { Label = BotDefaultsViewModel.ModelLabel };

    private readonly Switch memory = new() { Label = BotDefaultsViewModel.MemoryLabel };

    private readonly Switch memoryChangeable = Changeable();

    private readonly Select speak = new() { Label = BotDefaultsViewModel.SpeakLabel };

    private readonly Select live = new() { Label = BotDefaultsViewModel.LiveLabel };

    private readonly Select sandbox = new() { Label = BotDefaultsViewModel.SandboxLabel };

    private readonly Select network = new() { Label = BotDefaultsViewModel.NetworkLabel };

    private readonly Switch desktop = new() { Label = BotDefaultsViewModel.DesktopLabel };

    private readonly Switch sandboxChangeable = Changeable();

    private readonly Field steps = new() { Label = BotDefaultsViewModel.StepsLabel, Placeholder = BotDefaultsViewModel.SpaceLimit };

    private readonly Field tokens = new() { Label = BotDefaultsViewModel.TokensLabel, Placeholder = BotDefaultsViewModel.SpaceLimit };

    private readonly Field handoffs = new() { Label = BotDefaultsViewModel.HandoffsLabel, Placeholder = BotDefaultsViewModel.SpaceLimit };

    private readonly Switch limitsChangeable = Changeable();

    private readonly Dictionary<string, Button> applyButtons = [];

    private readonly Dictionary<string, StackPanel> lists = [];

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote saved = new() { Kind = NoteKind.Ok };

    private readonly TextBlock applyHint = BotParts.Hint();

    private readonly Button save = new() { Content = BotDefaultsViewModel.SaveLabel, Kind = ButtonKind.Primary, HorizontalAlignment = HorizontalAlignment.Left };

    private string? listShown;

    private string? noticeShown;

    private bool showing;

    #endregion

    #region Constructors

    public BotDefaultsPage()
    {
        Content = layout;
        layout.Body.Add(new ScreenHeader { Title = BotDefaultsViewModel.ScreenTitle });
        layout.Body.Add(Styles.Text(BotDefaultsViewModel.Job, "DvTextParagraph"));
        layout.Body.Add(notice);
        layout.Body.Add(ready);

        modelChoice.OnChanged(() => showing, model.ChooseModel);
        memory.OnChanged(() => showing, model.ChooseMemory);
        memoryChangeable.OnChanged(() => showing, model.MemoryChangeable);
        speak.OnChanged(() => showing, model.ChooseSpeak);
        live.OnChanged(() => showing, model.ChooseLive);
        sandbox.OnChanged(() => showing, model.ChooseSandbox);
        network.OnChanged(() => showing, model.ChooseNetwork);
        desktop.OnChanged(() => showing, model.ChooseDesktop);
        sandboxChangeable.OnChanged(() => showing, model.SandboxChangeable);
        steps.OnChanged(() => showing, model.ChooseMaxSteps);
        tokens.OnChanged(() => showing, model.ChooseMaxTokens);
        handoffs.OnChanged(() => showing, model.ChooseMaxHandoffs);
        limitsChangeable.OnChanged(() => showing, model.LimitsChangeable);
        save.Click += async (_, _) => await model.Save();

        AutomationProperties.SetAutomationId(modelChoice, "BotDefaultModel");
        AutomationProperties.SetAutomationId(memory, "BotDefaultMemory");
        AutomationProperties.SetAutomationId(sandbox, "BotDefaultSandbox");
        AutomationProperties.SetAutomationId(steps, "BotDefaultMaxSteps");
        AutomationProperties.SetAutomationId(save, "SaveBotDefaults");

        ready.Children.Add(memberNote);
        ready.Children.Add(Card(BotDefaultChoices.Model, modelChoice));
        ready.Children.Add(Card(BotDefaultChoices.Memory, Pair(memory, memoryChangeable)));
        ready.Children.Add(Card(BotDefaultChoices.Voice, Pair(speak, live)));
        ready.Children.Add(Card(BotDefaultChoices.Sandbox, Pair(sandbox, network), Pair(desktop, sandboxChangeable)));
        ready.Children.Add(Card(BotDefaultChoices.Limits, Pair(steps, tokens, handoffs), limitsChangeable));
        ready.Children.Add(problem);
        ready.Children.Add(saved);
        ready.Children.Add(applyHint);
        ready.Children.Add(save);
        ready.Children.Add(LockList());

        model.PropertyChanged += (_, _) => Refresh();
        Unloaded += (_, _) => model.Leave();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Bot defaults · DroverHand";

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => model.Open();

    private static PairPanel Pair(params UIElement[] controls)
    {
        var panel = new PairPanel();
        panel.Fill(controls);
        return panel;
    }

    private static Switch Changeable() => new() { Label = BotDefaultsViewModel.ChangeableLabel, About = BotDefaultsViewModel.ChangeableAbout };

    // The bots a save brings down to a locked default, shown in place of the save until the person confirms or cancels.
    private StackPanel LockList()
    {
        var list = new StackPanel { Spacing = Tokens.Number("DvSpace2"), Visibility = Visibility.Collapsed };
        lists[BotDefaultChoices.Lock] = list;
        return list;
    }

    // One setting: its name, its controls, its "Apply to all bots", and the list that button opens, under it.
    private Facet Card(string setting, params UIElement[] controls)
    {
        var apply = new Button { Content = BotDefaultsViewModel.ApplyLabel, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(apply, $"{BotDefaultsViewModel.ApplyLabel}: {BotDefaultChoices.Title(setting)}");
        AutomationProperties.SetAutomationId(apply, $"ApplyBotDefault-{setting}");
        apply.Click += async (_, _) => await model.ListChanges(setting);
        applyButtons[setting] = apply;

        var list = new StackPanel { Spacing = Tokens.Number("DvSpace2"), Visibility = Visibility.Collapsed };
        lists[setting] = list;

        return PageParts.Card([PageParts.CardTitle(BotDefaultChoices.Title(setting)), .. controls, apply, list]);
    }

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

            var locked = !model.CanManage || model.Working is not null;
            memberNote.Shown(!model.CanManage);
            modelChoice.Show(model.ModelChoices, model.Model);
            memory.Show(model.Draft.MemoryEnabled);
            memoryChangeable.Show(model.Draft.MemoryChangeable);
            speak.Show(model.SpeakChoices, model.Speak);
            live.Show(model.LiveChoices, model.Live);
            sandbox.Show(model.SandboxChoices, model.Draft.SandboxPolicy);
            network.Show(model.NetworkChoices, model.Draft.SandboxNetwork);
            network.Shown(model.HasSandbox);
            desktop.Show(model.Draft.SandboxDesktop);
            desktop.Shown(model.HasSandbox && model.DesktopAllowed);
            sandboxChangeable.Show(model.Draft.SandboxChangeable);
            steps.Show(model.MaxSteps);
            tokens.Show(model.MaxTokens);
            handoffs.Show(model.MaxHandoffs);
            limitsChangeable.Show(model.Draft.LimitsChangeable);

            foreach (var select in new[] { modelChoice, speak, live, sandbox, network })
            {
                select.Disabled = locked;
            }

            foreach (var toggle in new[] { memory, memoryChangeable, desktop, sandboxChangeable, limitsChangeable })
            {
                toggle.IsEnabled = !locked;
            }

            foreach (var field in new[] { steps, tokens, handoffs })
            {
                field.Disabled = locked;
            }

            foreach (var (setting, apply) in applyButtons)
            {
                apply.Shown(model.CanManage && model.Preview?.Setting != setting);
                apply.IsEnabled = model.CanApply;
            }

            ShowList();
            problem.Show(model.Problem);
            saved.Show(model.Notice);
            applyHint.Show(model.ApplyHint);
            applyHint.Shown(model.CanManage && model.ApplyHint is not null);

            // While a list is open its confirm is the one primary action; the save comes back when it closes.
            save.Shown(model.CanManage && model.Preview is null);
            save.Content = model.Working ?? BotDefaultsViewModel.SaveLabel;
            save.IsEnabled = model.HasChanges && model.Working is null;
        }
        finally
        {
            showing = false;
        }
    }

    // The list "Apply to all bots" opened, under its card's button: each bot with what it has now and what it gets, then
    // the confirm. Built again only when the list changes, so its buttons keep the focus.
    private void ShowList()
    {
        var preview = model.Preview;
        var key = preview is null ? null : $"{preview.Setting}:{preview.Fingerprint}:{model.PreviewNote}:{model.Working}";
        if (key == listShown)
        {
            return;
        }

        listShown = key;
        foreach (var list in lists.Values)
        {
            list.Children.Clear();
            list.Shown(false);
        }

        if (preview is null || !lists.TryGetValue(preview.Setting, out var host))
        {
            return;
        }

        host.Shown(true);
        if (model.PreviewNote is { } note)
        {
            host.Children.Add(new StatusNote { Kind = NoteKind.Info, Text = note });
        }

        if (preview.Setting == BotDefaultChoices.Lock)
        {
            host.Children.Add(Styles.Text(BotDefaultsViewModel.LockListAbout, "DvTextParagraph"));
        }

        if (preview.Changes.Count == 0)
        {
            host.Children.Add(Styles.Text(model.EmptyListWords, "DvTextSecondary"));
        }

        var name = preview.Setting == BotDefaultChoices.Lock
            ? BotDefaultsViewModel.LockListName
            : $"{BotDefaultsViewModel.ApplyLabel}: {BotDefaultChoices.Title(preview.Setting)}";
        var rows = new NamedGroup(name, "DvSpace2") { Role = AutomationControlType.List };
        foreach (var change in preview.Changes)
        {
            rows.Children.Add(BotParts.Column(
                "DvSpace1",
                Styles.Text(change.BotName, "DvTextLabel"),
                Styles.Text(BotDefaultChoices.Now(change), "DvTextSecondary"),
                Styles.Text(BotDefaultChoices.After(change), "DvTextSecondary")));
        }

        host.Children.Add(rows);

        var cancel = new Button { Content = BotDefaultsViewModel.CancelLabel, Kind = ButtonKind.Quiet };
        cancel.Click += (_, _) => model.CancelApply();
        AutomationProperties.SetAutomationId(cancel, "CancelApplyBotDefault");
        if (preview.Changes.Count == 0)
        {
            host.Children.Add(cancel);
            return;
        }

        var confirm = new Button { Content = model.Working ?? model.ConfirmWords, Kind = ButtonKind.Primary, IsEnabled = model.Working is null };
        confirm.Click += async (_, _) => await model.Apply();
        AutomationProperties.SetAutomationId(confirm, "ConfirmApplyBotDefault");
        host.Children.Add(PageParts.Row(confirm, cancel));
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
            "loading" => PageParts.Waiting(BotDefaultsViewModel.Loading),
            _ => Failed(),
        };
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState
        {
            Title = BotDefaultsViewModel.LoadFailedTitle,
            Cause = model.LoadProblem ?? string.Empty,
            ActionLabel = BotDefaultsViewModel.TryAgain,
        };
        failed.Action += async (_, _) => await model.Load();
        return failed;
    }

    #endregion
}
