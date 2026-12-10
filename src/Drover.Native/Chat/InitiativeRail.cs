namespace Drover.Native.Chat;

/// <summary>One person's initiative settings and game plan on a bot's page.</summary>
public sealed class InitiativeRail : Grid
{
    #region Private Fields

    private readonly InitiativeRailViewModel model;

    private readonly Batch batch;

    private readonly StackPanel column = new()
    {
        Spacing = Tokens.Number("DvSpace4"),
        Padding = new(Tokens.Number("DvSpace4")),
    };

    private readonly TextBlock loading = Styles.Text("Loading initiative.", "DvTextSecondary");

    private readonly EmptyState failed = new()
    {
        Title = "DroverHand could not load initiative",
        Cause = "The server did not answer.",
        ActionLabel = "Try again",
    };

    private readonly StatusNote availability = new();

    private readonly Select level = new();

    private readonly Switch conversations = new() { Label = "Conversations" };

    private readonly Switch notes = new() { Label = "Notes" };

    private readonly Switch toolReads = new() { Label = "Tool reads" };

    private readonly StackPanel feeds = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Select afterUntrusted = new() { Label = "After reading text from other people or the web" };

    private readonly Switch pause = new() { Label = "Pause for today" };

    private readonly StatusNote paused = new() { Kind = NoteKind.Info };

    private readonly TextBlock lastPass = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock brief = Styles.Text(null, "DvTextSecondary");

    private readonly PairPanel quiet = new();

    private readonly Field quietStart = new() { Label = "Quiet hours start" };

    private readonly Field quietEnd = new() { Label = "Quiet hours end" };

    private readonly Field timeZone = new() { Label = "Time zone" };

    private readonly Field briefTime = new() { Label = "Morning brief time" };

    private readonly Select budgetMode = new() { Label = "Daily budget" };

    private readonly Field budget = new() { Label = "Amount" };

    private readonly TextBlock spend = Styles.Text(null, "DvTextSecondary");

    private readonly StatusNote budgetSpent = new() { Kind = NoteKind.Info };

    private readonly Button save = new()
    {
        Kind = ButtonKind.Primary,
        Content = "Save initiative settings",
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly StatusNote saveProblem = new() { Kind = NoteKind.Danger };

    private readonly Disclosure gamePlan = new() { Title = "See the game plan" };

    private readonly StackPanel planBody = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly StackPanel planEntries = new() { Spacing = Tokens.Number("DvSpace2") };

    private ScrollViewer? scroller;

    private EventHandler<ScrollViewerViewChangedEventArgs>? viewChanged;

    private readonly Select newList = new() { Label = "List" };

    private readonly TextArea newText = new() { Label = "New plan entry", Rows = 2 };

    private readonly Button add = new()
    {
        Kind = ButtonKind.Primary,
        Content = "Add entry",
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private bool showing;

    private Guid? editing;

    private Guid? optionBotId;

    #endregion

    #region Constructors

    public InitiativeRail()
        : this(Pieces.Make<InitiativeRailViewModel>())
    {
    }

    internal InitiativeRail(InitiativeRailViewModel model)
    {
        this.model = model;
        batch = new(this, Apply, Draw);
        Build();
        model.PropertyChanged += (_, _) => batch.Draw();
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty BotProperty =
        Dp.Register<InitiativeRail, BotSummary?>(nameof(Bot), null, rail => rail.batch.Values());

    public static readonly DependencyProperty VersionProperty =
        Dp.Register<InitiativeRail, int>(nameof(Version), 0, rail => rail.batch.Values());

    public BotSummary? Bot
    {
        get => (BotSummary?)GetValue(BotProperty);
        set => SetValue(BotProperty, value);
    }

    public int Version
    {
        get => (int)GetValue(VersionProperty);
        set => SetValue(VersionProperty, value);
    }

    #endregion

    #region Public Methods

    public void UseScroll(ScrollViewer scroll)
    {
        scroller = scroll;
        viewChanged = (_, _) => RevealPlanNearEdge();
        scroll.ViewChanged += viewChanged;
        Unloaded += (_, _) => scroll.ViewChanged -= viewChanged;
    }

    #endregion

    #region Private Methods

    private void Build()
    {
        Pieces.SayWhenShown(loading);
        failed.Action += async (_, _) => await model.Load();
        budgetMode.Options =
        [
            .. InitiativeRailViewModel.BudgetChoices.Select(
                value => new SelectOption(value, InitiativeRailViewModel.BudgetName(value))),
        ];
        newList.Options =
        [
            new("goals", "Goals"),
            new("ideas", "Ideas"),
            new("loops", "Open loops"),
            new("upcoming", "Upcoming"),
        ];
        newList.Value = "goals";
        level.OnChanged(() => showing, value => model.Level = value);
        conversations.OnChanged(() => showing, value => model.Conversations = value);
        notes.OnChanged(() => showing, value => model.Notes = value);
        toolReads.OnChanged(() => showing, value => model.ToolReads = value);
        afterUntrusted.Options =
        [
            .. InitiativeRailViewModel.AfterUntrustedChoices.Select(
                value => new SelectOption(value, InitiativeRailViewModel.AfterUntrustedName(value))),
        ];
        afterUntrusted.OnChanged(() => showing, value => model.ActAfterUntrusted = value);
        pause.OnChanged(() => showing, value => _ = model.Pause(value));
        quietStart.OnChanged(() => showing, value => model.QuietStart = value);
        quietEnd.OnChanged(() => showing, value => model.QuietEnd = value);
        timeZone.OnChanged(() => showing, value => model.TimeZone = value);
        briefTime.OnChanged(() => showing, value => model.BriefTime = value);
        budgetMode.OnChanged(() => showing, value => model.BudgetMode = value);
        budget.OnChanged(() => showing, value => model.Budget = value);
        save.Click += async (_, _) => await model.Save();
        add.Click += async (_, _) =>
        {
            if (!string.IsNullOrWhiteSpace(newText.Value))
            {
                await model.Add(newList.Value, newText.Value);
                newText.Value = string.Empty;
            }
        };
        quiet.Children.Add(quietStart);
        quiet.Children.Add(quietEnd);
        planBody.Children.Add(planEntries);
        planBody.Children.Add(newList);
        planBody.Children.Add(newText);
        planBody.Children.Add(add);
        gamePlan.Body = planBody;
        column.Children.Add(loading);
        column.Children.Add(failed);
        column.Children.Add(availability);
        column.Children.Add(pause);
        column.Children.Add(paused);
        column.Children.Add(lastPass);
        column.Children.Add(brief);
        column.Children.Add(level);
        column.Children.Add(afterUntrusted);
        column.Children.Add(conversations);
        column.Children.Add(notes);
        column.Children.Add(toolReads);
        column.Children.Add(feeds);
        column.Children.Add(quiet);
        column.Children.Add(timeZone);
        column.Children.Add(briefTime);
        column.Children.Add(budgetMode);
        column.Children.Add(budget);
        column.Children.Add(spend);
        column.Children.Add(budgetSpent);
        column.Children.Add(saveProblem);
        column.Children.Add(save);
        column.Children.Add(gamePlan);
        Children.Add(column);
    }

    private async void Apply()
    {
        if (Bot is not { } bot)
        {
            return;
        }

        (model.Bot, model.Version) = (bot, Version);
        await model.ParametersSet();
    }

    private void Draw()
    {
        if (Bot is not { } bot)
        {
            return;
        }

        showing = true;
        try
        {
            var ready = model.State is InitiativePanelState.Ready;
            loading.Visibility = Shown(model.State is InitiativePanelState.Loading);
            failed.Visibility = Shown(model.State is InitiativePanelState.Failed);
            failed.Cause = model.Problem ?? "The server did not answer.";
            foreach (var control in column.Children.Skip(2))
            {
                control.Visibility = Shown(ready);
            }

            if (!ready)
            {
                return;
            }

            if (optionBotId != bot.Id)
            {
                optionBotId = bot.Id;
                level.Options =
                [
                    .. InitiativeRailViewModel.LevelChoices.Select(
                        value => new SelectOption(
                            value,
                            InitiativeRailViewModel.LevelName(value, bot.Name))),
                ];
            }

            level.Label = model.LevelLabel;
            level.Value = model.Level;
            afterUntrusted.Value = model.ActAfterUntrusted;
            afterUntrusted.Visibility = Shown(model.ShowsAfterUntrusted);
            pause.Value = model.Paused;
            pause.Visibility = Shown(model.Level is not "off");
            paused.Text = model.PausedWords;
            lastPass.Text = model.LastPassWords;
            brief.Text = model.BriefWords;
            brief.Visibility = Shown(model.BriefWords.Length > 0);
            DrawFeeds();
            conversations.Value = model.Conversations;
            notes.Value = model.Notes;
            toolReads.Value = model.ToolReads;
            quietStart.Show(model.QuietStart);
            quietEnd.Show(model.QuietEnd);
            timeZone.Show(model.TimeZone);
            briefTime.Show(model.BriefTime);
            budgetMode.Value = model.BudgetMode;
            budget.Show(model.Budget);
            budget.Visibility = Shown(model.BudgetMode is not "none");
            spend.Text = model.SpendWords;
            budgetSpent.Text = model.BudgetSpentWords;
            availability.Text = model.Availability;
            availability.Kind = model.DeploymentAllowed && model.BotAllowed ? NoteKind.Info : NoteKind.Danger;
            saveProblem.Text = model.SaveProblem;
            save.IsEnabled = !model.Saving;
            gamePlan.Shown(model.Plan.Count > 0 || model.Level is not "off");
            DrawPlan();
        }
        finally
        {
            showing = false;
        }
    }

    private void DrawFeeds()
    {
        feeds.Children.Clear();
        feeds.Visibility = Shown(model.ShowsFeeds);

        if (!model.ShowsFeeds)
        {
            return;
        }

        feeds.Children.Add(Styles.Text("Start a pass when one of these changes", "DvTextSecondary"));

        foreach (var feed in model.Feeds)
        {
            var choice = new Switch { Label = $"{feed.Name} ({feed.Connection})", Value = model.IsFeedChosen(feed.ToolId) };
            choice.OnChanged(() => showing, value => model.ChooseFeed(feed.ToolId, value));
            feeds.Children.Add(choice);
        }
    }

    private void DrawPlan()
    {
        planEntries.Children.Clear();
        foreach (var entry in model.ShownPlan)
        {
            var row = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
            if (editing == entry.Id)
            {
                var field = new TextArea { Label = "Plan entry", Rows = 3, Value = entry.Text };
                var keep = new Button { Kind = ButtonKind.Primary, Content = "Save entry" };
                var cancel = new Button { Content = "Cancel" };
                keep.Click += async (_, _) =>
                {
                    await model.Change(entry, entry.List, field.Value);
                    editing = null;
                };
                cancel.Click += (_, _) =>
                {
                    editing = null;
                    DrawPlan();
                };
                row.Children.Add(field);
                row.Children.Add(new FlowPanel { Gap = Tokens.Number("DvSpace2"), Children = { keep, cancel } });
            }
            else
            {
                row.Children.Add(Styles.Text(entry.Text));
                row.Children.Add(Styles.Text($"{entry.List} · {entry.Source}", "DvTextCaption"));
                var change = new IconButton { Icon = IconName.Edit, Label = $"Change plan entry: {entry.Text}" };
                change.Click += (_, _) =>
                {
                    editing = entry.Id;
                    DrawPlan();
                };
                var remove = new Button { Content = "Remove" };
                AutomationProperties.SetName(remove, $"Remove plan entry: {entry.Text}");
                remove.Click += async (_, _) => await model.Remove(entry);
                row.Children.Add(new FlowPanel { Gap = Tokens.Number("DvSpace2"), Children = { change, remove } });
            }

            planEntries.Children.Add(new Facet
            {
                Role = FacetRole.Control,
                Fill = Tokens.Brush(this, "DvBg2"),
                Padding = new(Tokens.Number("DvSpace3")),
                Children = { row },
            });
        }
    }

    private void RevealPlanNearEdge()
    {
        if (!IsLoaded || !gamePlan.Open || planEntries.ActualHeight <= 0 || scroller is not { IsLoaded: true } scroll)
        {
            return;
        }

        var top = planEntries.TransformToVisual(scroll).TransformPoint(new()).Y;
        var bottom = top + planEntries.ActualHeight;
        var changed = false;
        if (top < 64)
        {
            changed = model.RevealEarlierPlanEntries();
        }

        if (bottom > scroll.ViewportHeight - 64)
        {
            changed = model.RevealLaterPlanEntries() || changed;
        }

        if (changed)
        {
            DrawPlan();
        }
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
