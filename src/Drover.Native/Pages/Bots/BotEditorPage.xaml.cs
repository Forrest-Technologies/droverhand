namespace Drover.Native.Pages;

/// <summary>
/// The bot editor. Its job: make one bot yours, its name, character, purpose, and instructions, then open only the
/// section you need. The definition is saved together; tools, rules, and schedules are saved as each is changed.
/// </summary>
public sealed partial class BotEditorPage : Screen
{
    #region Private Fields

    private readonly HiddenStatus saveWordsSaid = new();

    private readonly ScreenHeader header = new() { BackLabel = BotEditorViewModel.Back, BackAddress = Addresses.Bots };

    private readonly Grid identity = new() { ColumnSpacing = Tokens.Number("DvSpace3") };

    private readonly Avatar avatar = new() { Size = 96 };

    private readonly Field name = new() { Label = BotEditorViewModel.NameLabel, MaxLength = FieldLimits.BotName };

    private readonly Field handle = new() { Label = BotEditorViewModel.HandleLabel, Hint = BotEditorViewModel.HandleHint, MaxLength = FieldLimits.BotHandle };

    private readonly Grid handleRow = new() { ColumnSpacing = Tokens.Number("DvSpace1"), HorizontalAlignment = HorizontalAlignment.Left };

    private readonly TextBlock handleWords = Styles.Text(null, "DvTextLabel");

    private readonly Badge paused = new() { Text = BotEditorViewModel.PausedBadge, Kind = BadgeKind.Warn };

    private readonly Menu menu = new()
    {
        Label = BotEditorViewModel.MenuLabel,
        TriggerIcon = IconName.More,
        ShowTriggerLabel = false,
    };

    private readonly MenuItem pause = MenuItem.Marked(IconName.Pause, BotEditorViewModel.PauseLabel);

    private readonly MenuItem resume = MenuItem.Marked(IconName.Play, BotEditorViewModel.ResumeLabel);

    private readonly StatusNote actionProblem = new() { Kind = NoteKind.Danger };

    private readonly TextArea purpose = new() { Label = BotEditorViewModel.PurposeLabel, Rows = 2, Hint = BotEditorViewModel.PurposeHint, MaxLength = FieldLimits.BotDescription };

    private readonly TextArea instructions = new() { Label = BotEditorViewModel.InstructionsLabel, Rows = 4, Hint = BotEditorViewModel.InstructionsHint };

    private SpaceAddsView? spaceAdds;

    private readonly Dictionary<string, (Disclosure Frame, EditorPart Part)> sections = [];

    private readonly Facet saveBar = new();

    private readonly StackPanel saveState = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly StatusNote saveProblem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock saveWords = BotParts.Hint();

    private readonly Button discard = new() { Content = BotEditorViewModel.DiscardLabel };

    private readonly Button save = new() { Kind = ButtonKind.Primary };

    private readonly Dialog removing = new();

    private readonly TextBlock beneathWords = Styles.Text(null, "DvTextParagraph");

    private readonly FlowPanel removeActions = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly Dialog choosingParent = new() { Title = BotEditorViewModel.SelectParentLabel };

    private readonly StackPanel parentRows = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Dialog leaving = new() { Title = BotEditorViewModel.LeaveTitle };

    private readonly TextBlock leaveCause = Styles.Text(null, "DvTextParagraph");

    private bool built;

    private bool showing;

    private string? shownTitle;

    private string? removeChoices;

    private string? parentChoices;

    #endregion

    #region Constructors

    public BotEditorPage()
    {
        InitializeComponent();
        header.Actions.Add(menu);
        Layout.Body.Insert(0, header);
        Loading.Text = BotEditorViewModel.Loading;
        Model.PropertyChanged += (_, _) => Show();
        Unloaded += (_, _) => Model.Close();
        Show();
    }

    #endregion

    #region Properties

    public override string Title => Model.Title;

    public BotEditorViewModel Model { get; } = Make<BotEditorViewModel>();

    #endregion

    #region Private Methods

    protected override async Task Opened(RouteMatch<Type> route)
    {
        if (route.GuidParameter("BotId") is { } botId)
        {
            await Model.Open(botId, route.QueryValue("section"));
        }
        else
        {
            await Model.OpenUnmade(Guid.TryParse(route.QueryValue("parent"), out var parent) ? parent : null);
        }
    }

    private void Show()
    {
        var state = Model.State;
        ShowStage(state);
        header.Title = state is BotEditorState.Shown ? Model.ShownName : "Bot";
        menu.Shown(state is BotEditorState.Shown && !Model.IsNew);
        Loading.Shown(state is BotEditorState.Loading);
        Form.Shown(state is BotEditorState.Shown);

        if (state is BotEditorState.Shown)
        {
            Build();
            showing = true;
            try
            {
                ShowForm();
            }
            finally
            {
                showing = false;
            }
        }

        if (shownTitle != Title && ((App)Application.Current).MainWindow is { } window && Frame?.Content == this)
        {
            shownTitle = Title;
            PlatformShell.SetTitle(window, Title);
        }
    }

    private void ShowStage(BotEditorState state)
    {
        var wanted = state switch
        {
            BotEditorState.Failed => BotEditorViewModel.LoadFailedTitle,
            BotEditorState.NotPermitted => BotEditorViewModel.NotPermittedTitle,
            BotEditorState.Missing => BotEditorViewModel.MissingTitle,
            _ => null,
        };

        Stage.Shown(wanted is not null);

        if ((Stage.Content as EmptyState)?.Title == wanted && (state is not BotEditorState.Failed || ((EmptyState)Stage.Content!).Cause == Model.LoadProblem))
        {
            return;
        }

        Stage.Content = state switch
        {
            BotEditorState.Failed => Failed(),
            BotEditorState.NotPermitted => new EmptyState
            {
                Title = BotEditorViewModel.NotPermittedTitle,
                Cause = BotEditorViewModel.NotPermittedCause,
                ActionLabel = BotEditorViewModel.NotPermittedAction,
                ActionHref = BotEditorViewModel.NotPermittedAddress,
            },
            BotEditorState.Missing => new EmptyState
            {
                Title = BotEditorViewModel.MissingTitle,
                Cause = BotEditorViewModel.MissingCause,
                ActionLabel = BotEditorViewModel.MissingAction,
                ActionHref = BotEditorViewModel.MissingAddress,
            },
            _ => null,
        };
        Stage.Shown(Stage.Content is not null);
    }

    private EmptyState Failed()
    {
        var failed = new EmptyState { Title = BotEditorViewModel.LoadFailedTitle, Cause = Model.LoadProblem ?? string.Empty, ActionLabel = BotEditorViewModel.TryAgain };
        failed.Action += (_, _) => _ = Model.Load();
        return failed;
    }

    #endregion

    #region Building

    // The form is built once the bot is read: its parts then stay, and each change only shows what differs.
    private void Build()
    {
        if (built)
        {
            return;
        }

        built = true;
        var column = new StackPanel { Spacing = Tokens.Number("DvSpace4") };
        column.Children.Add(Identity());
        column.Children.Add(actionProblem);
        column.Children.Add(purpose.OnChanged(() => showing, value => Model.Edit(draft => draft.DescriptionForBots = value)));
        if (!Model.IsNew)
        {
            column.Children.Add(Sections("Personality", BotEditorViewModel.LookSection, BotEditorViewModel.VoiceSection));
        }

        column.Children.Add(instructions.OnChanged(() => showing, value => Model.Edit(draft => draft.Instructions = value)));
        spaceAdds = new SpaceAddsView(Model, () => showing);
        column.Children.Add(spaceAdds);
        column.Children.Add(Sections("Model and memory", BotEditorViewModel.ModelSection, BotEditorViewModel.MemorySection));
        if (!Model.IsNew)
        {
            column.Children.Add(Sections("Access and automation", BotEditorViewModel.ToolsSection,
                BotEditorViewModel.RulesSection, BotEditorViewModel.RoutinesSection, BotEditorViewModel.SandboxSection));
        }

        column.Children.Add(Sections("Team and limits", BotEditorViewModel.TeamSection, BotEditorViewModel.LimitsSection));
        column.Children.Add(SaveBar());
        Form.Children.Add(column);
        Form.Children.Add(saveWordsSaid);
        Form.Children.Add(Removing());
        Form.Children.Add(ChoosingParent());
        Form.Children.Add(Leaving());
        StickyBottom.Hold(saveBar, "DvSpace3");
    }

    private Grid Identity()
    {
        name.OnChanged(() => showing, Model.Rename).Submitted += (_, _) => _ = Model.Save();
        handle.OnChanged(() => showing, value => Model.Edit(draft => draft.Handle = value)).Submitted += (_, _) => _ = Model.Save();
        var changeHandle = new IconButton { Icon = IconName.Edit, Label = BotEditorViewModel.ChangeHandleLabel };
        changeHandle.Click += (_, _) =>
        {
            Model.ChangeHandle();
            handle.TakeFocus();
        };
        handleRow.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        handleRow.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        handleRow.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(changeHandle, 1);
        Grid.SetColumn(paused, 2);
        handleWords.TextWrapping = TextWrapping.NoWrap;
        handleWords.TextTrimming = TextTrimming.CharacterEllipsis;
        handleWords.VerticalAlignment = paused.VerticalAlignment = VerticalAlignment.Center;
        handleRow.Children.Add(handleWords);
        handleRow.Children.Add(changeHandle);
        handleRow.Children.Add(paused);

        // In the order of the alphabet, so one is found by its name. Removing the bot stays last.
        menu.Items.Add(PageParts.MenuEntry(IconName.Copy, BotEditorViewModel.DuplicateLabel, () => _ = Model.Duplicate()));
        menu.Items.Add(PageParts.MenuEntry(IconName.StateDoing, "Initiative", Model.OpenInitiative));
        menu.Items.Add(pause);
        menu.Items.Add(PageParts.MenuEntry(IconName.Download, BotEditorViewModel.SaveAsFileLabel, () => _ = Model.SaveAsFile(PlatformFiles.SaveText)));
        menu.Items.Add(PageParts.MenuEntry(IconName.Crew, BotEditorViewModel.SelectParentLabel, Model.AskToChooseParent));
        menu.Items.Add(PageParts.MenuEntry(IconName.Remove, BotEditorViewModel.RemoveLabel, Model.AskToRemove, removes: true));
        pause.Selected += (_, _) => _ = Model.Pause();
        resume.Selected += (_, _) => _ = Model.Resume();

        var names = BotParts.Column("DvSpace1", name, handle, handleRow);
        identity.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        identity.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        identity.RowDefinitions.Add(new() { Height = GridLength.Auto });
        avatar.VerticalAlignment = VerticalAlignment.Top;
        Grid.SetColumn(names, 1);
        identity.Children.Add(avatar);
        identity.Children.Add(names);
        identity.SizeChanged += (_, args) => avatar.Size = args.NewSize.Width < (double)Styles.Dictionary["DvBreakPhone"] ? 48 : 96;
        return identity;
    }

    private StackPanel Sections(string heading, params string[] names)
    {
        var column = new StackPanel { Spacing = Tokens.Number("DvSpace2") };

        column.Children.Add(PageParts.CardTitle(heading));
        foreach (var section in names)
        {
            EditorPart part = section switch
            {
                BotEditorViewModel.ModelSection => new ModelSectionView(Model),
                BotEditorViewModel.LookSection => new LookSectionView(Model),
                BotEditorViewModel.VoiceSection => new VoiceSectionView(Model),
                BotEditorViewModel.ToolsSection => new ToolsSectionView(Model),
                BotEditorViewModel.RulesSection => new RulesSectionView(Model),
                BotEditorViewModel.MemorySection => new MemorySectionView(Model),
                BotEditorViewModel.RoutinesSection => new RoutinesSectionView(Model),
                BotEditorViewModel.SandboxSection => new SandboxSectionView(Model),
                BotEditorViewModel.TeamSection => new TeamSectionView(Model),
                _ => new LimitsSectionView(Model),
            };
            var frame = new Disclosure { Title = section, Body = part, Dense = true, SummaryWraps = false, Inset = "DvSpace3" };
            frame.RegisterPropertyChangedCallback(Disclosure.OpenProperty, (_, _) =>
            {
                if (!showing && frame.Open != Model.IsOpen(section))
                {
                    Model.Toggle(section, frame.Open);
                }
            });
            sections[section] = (frame, part);
            column.Children.Add(frame);
        }

        return column;
    }

    // Saving stays in reach while the page scrolls.
    private Facet SaveBar()
    {
        saveBar.Role = FacetRole.Frame;
        saveBar.WhenShownOrRethemed(() => (saveBar.Edge, saveBar.Fill) = (Tokens.Brush(saveBar, "DvLine"), Tokens.Brush(saveBar, "DvBg2")));
        AutomationProperties.SetAccessibilityView(saveWords, AccessibilityView.Raw);
        saveState.Children.Add(saveProblem);
        saveState.Children.Add(saveWords);
        saveState.VerticalAlignment = VerticalAlignment.Center;
        discard.Click += (_, _) => Model.Discard();
        save.Click += (_, _) => _ = Model.Save();
        discard.VerticalAlignment = save.VerticalAlignment = VerticalAlignment.Center;
        var actions = PageParts.Row(discard, save);
        saveBar.Padding = new(Tokens.Number("DvSpace2"));
        saveBar.Children.Add(new WrapRow { Children = { saveState, actions } });
        return saveBar;
    }

    private Dialog Removing()
    {
        removing.Body = BotParts.Column("DvSpace3", Styles.Text(BotEditorViewModel.RemoveCause, "DvTextParagraph"), beneathWords);
        removing.Actions = removeActions;
        removing.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!showing && removing.Open != Model.Removing)
            {
                Model.SetRemoving(removing.Open);
            }
        });
        return removing;
    }

    private Dialog ChoosingParent()
    {
        choosingParent.Body = BotParts.Column("DvSpace3", Styles.Text(BotEditorViewModel.SelectParentCause, "DvTextParagraph"), parentRows);
        choosingParent.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!showing && choosingParent.Open != Model.ChoosingParent)
            {
                Model.SetChoosingParent(choosingParent.Open);
            }
        });
        return choosingParent;
    }

    private Dialog Leaving()
    {
        leaving.Body = leaveCause;
        leaving.Actions = PageParts.Row(
            BotParts.Action(BotEditorViewModel.StayHere, () => Model.SetLeaving(false)),
            BotParts.Action(BotEditorViewModel.LeaveLabel, Model.Leave, ButtonKind.Danger));
        leaving.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!showing && leaving.Open != Model.Leaving)
            {
                Model.SetLeaving(leaving.Open);
            }
        });
        return leaving;
    }

    #endregion

    #region Showing

    private void ShowForm()
    {
        var draft = Model.Draft!;
        avatar.BotName = Model.ShownName;
        avatar.Hue = Model.Hue;
        avatar.ImageUrl = Model.PictureAddress;
        name.Show(draft.Name);
        handle.Shown(Model.EditingHandle).Show(draft.Handle);
        handleRow.Shown(!Model.EditingHandle);
        handleWords.Show(Model.HandleShown);
        paused.Shown(Model.IsPaused);
        var previous = menu.Items.IndexOf(Model.IsPaused ? pause : resume);
        if (previous >= 0)
        {
            menu.Items[previous] = Model.IsPaused ? resume : pause;
        }

        actionProblem.Show(Model.ActionProblem);
        purpose.Show(draft.DescriptionForBots);
        instructions.Show(draft.Instructions);
        spaceAdds?.Show();
        ShowSections();
        ShowSaving();
        ShowDialogs();
    }

    private void ShowSections()
    {
        foreach (var (section, (frame, part)) in sections)
        {
            frame.Shown(Model.ShowsSection(section));

            if (!Model.ShowsSection(section))
            {
                continue;
            }

            frame.Summary = Model.IsOpen(section) ? null : Model.Summary(section);
            if (frame.Open != Model.IsOpen(section))
            {
                frame.Open = Model.IsOpen(section);
            }

            if (frame.Open)
            {
                part.Show();
            }
        }

        if (Model.TakeOpenedSection() is { } opened && sections.TryGetValue(opened, out var target))
        {
            DispatcherQueue.TryEnqueue(
                Microsoft.UI.Dispatching.DispatcherQueuePriority.Low,
                () => target.Frame.StartBringIntoView(new() { AnimationDesired = false, VerticalAlignmentRatio = 0 }));
        }
    }

    private void ShowSaving()
    {
        // The words are always in the page, so a change of state is read out; the bar shows when there is something to act on.
        saveWordsSaid.Say(Model.SaveWords);
        saveBar.Shown(Model.ShowsSaveBar);
        saveProblem.Show(Model.SaveProblem);
        saveWords.Show(Model.SaveWords);
        discard.IsEnabled = !Model.Saving;
        save.IsEnabled = Model.CanSave;
        save.Content = Model.SaveLabel;
    }

    private void ShowDialogs()
    {
        removing.Title = Model.RemoveTitle;
        beneathWords.Shown(Model.HasBeneath).Show(Model.HasBeneath ? Model.BeneathWords : null);
        var choices = Model.HasBeneath ? Model.RemoveAllWords : string.Empty;

        if (removeChoices != choices)
        {
            removeChoices = choices;
            removeActions.Fill(Model.HasBeneath
                ?
                [
                    BotParts.Action(BotEditorViewModel.KeepBot, () => Model.SetRemoving(false)),
                    BotParts.Action(BotEditorViewModel.RemoveKeepRest, () => _ = Model.Remove(false), ButtonKind.Danger),
                    BotParts.Action(Model.RemoveAllWords, () => _ = Model.Remove(true), ButtonKind.Danger),
                ]
                :
                [
                    BotParts.Action(BotEditorViewModel.KeepBot, () => Model.SetRemoving(false)),
                    BotParts.Action(BotEditorViewModel.RemoveBot, () => _ = Model.Remove(null), ButtonKind.Danger),
                ]);
        }

        removing.Open = Model.Removing;
        ShowParentChoices();
        choosingParent.Open = Model.ChoosingParent;
        leaveCause.Show(Model.LeaveCause);
        leaving.Open = Model.Leaving;
    }

    private void ShowParentChoices()
    {
        var key = string.Join('|', Model.ParentChoices.Select(choice => $"{choice.BotId}:{choice.Name}:{choice.Current}"));

        if (parentChoices == key)
        {
            return;
        }

        parentChoices = key;
        parentRows.Fill(Model.ParentChoices.Select(choice =>
        {
            var pick = new Button
            {
                Content = choice.Current ? $"{choice.Name} (now)" : choice.Name,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                IsEnabled = !choice.Current,
            };
            pick.Click += (_, _) => _ = Model.MoveTo(choice.BotId);
            return (UIElement)pick;
        }));
    }

    #endregion
}
