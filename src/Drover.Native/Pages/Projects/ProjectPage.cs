namespace Drover.Native.Pages;

/// <summary>
/// One project, read first: what it holds, its conversations and its files. An owner or admin opens the sheet to
/// change its name and instructions, and asks before anything is removed.
/// </summary>
public sealed class ProjectPage : Screen
{
    #region Private Fields

    private readonly WorkLayout layout = new();

    private readonly ProjectViewModel model = Make<ProjectViewModel>();

    private readonly Navigator navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();

    private readonly StackPanel statePanel = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly StatusNote statusNote = new();

    private readonly StackPanel bodyPanel = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Tabs sections = new() { Label = "Project", Active = "chats" };

    private readonly TextBlock description = Styles.Text(null, "DvTextSecondary");

    private readonly Field descriptionField = new() { Label = "Description", MaxLength = FieldLimits.ProjectDescription };

    private readonly Disclosure assignments = new() { Title = "Project bots", Dense = true };

    private readonly Field filter = new() { Label = "Find a bot" };

    private readonly Field pickerFilter = new() { Label = "Find a bot" };

    private readonly StackPanel choices = new();

    private readonly StackPanel pickerRows = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly Sheet picker;

    private readonly ScreenHeader header = new()
    {
        Title = "Project",
        BackLabel = "Back to projects",
        BackAddress = Addresses.Projects,
    };

    private readonly IconButton editButton = new() { Icon = IconName.Settings, Label = "Edit project" };

    private readonly Menu moreMenu = new()
    {
        Label = "More",
        TriggerIcon = IconName.More,
        ShowTriggerLabel = false,
    };

    private readonly Field projectNameField = new() { Label = "Name", MaxLength = FieldLimits.ProjectName };

    private readonly TextArea instructionsField = new()
    {
        Label = "Instructions",
        Rows = 8,
        Hint = ProjectViewModel.InstructionsHint,
        MaxLength = FieldLimits.ProjectInstructions,
    };

    private readonly StatusNote editNote = new();

    private readonly TextBlock discardBody = Styles.Text(null, "DvTextParagraph");

    private readonly StatusNote removeProblem = new() { Kind = NoteKind.Danger };

    private readonly Button cancelEditButton = new() { Content = "Cancel" };

    private readonly Button saveButton = new() { Content = "Save changes", Kind = ButtonKind.Primary };

    private readonly Button keepEditingButton = new() { Content = ProjectViewModel.KeepEditingLabel };

    private readonly Button discardButton = new() { Content = ProjectViewModel.DiscardLabel, Kind = ButtonKind.Danger };

    private readonly Button keepProjectButton = new() { Content = ProjectViewModel.KeepProject };

    private readonly Button removeProjectButton = new()
    {
        Content = ProjectViewModel.RemoveProject,
        Kind = ButtonKind.Danger,
    };

    private readonly Button keepFileButton = new() { Content = ProjectViewModel.KeepFileLabel };

    private readonly Button removeFileButton = new()
    {
        Content = ProjectViewModel.RemoveFileAction,
        Kind = ButtonKind.Danger,
    };

    private readonly StackPanel movableRows = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Sheet editSheet;

    private readonly Dialog discardDialog;

    private readonly Dialog moveDialog;

    private readonly Dialog removeDialog;

    private readonly Dialog removeFileDialog;

    private bool showing;

    private bool updating;

    #endregion

    #region Constructors

    public ProjectPage()
    {
        AutomationProperties.SetAutomationId(editButton, "EditProject");
        editButton.Click += (_, _) =>
        {
            model.StartEditing();
            assignments.Open = false;
            filter.Value = string.Empty;
            ShowBots(choosing: false);
            Refresh();
        };
        moreMenu.Items.Add(PageParts.MenuEntry(IconName.Remove, ProjectViewModel.RemoveProject, () =>
        {
            model.PrepareRemove();
            Refresh();
        }, removes: true));
        header.Actions.Add(editButton);
        header.Actions.Add(moreMenu);

        AutomationProperties.SetAutomationId(projectNameField, "ProjectNameField");
        projectNameField.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) =>
        {
            if (!showing)
            {
                model.UpdateDraftName(projectNameField.Value);
            }
        });
        projectNameField.Submitted += async (_, _) =>
        {
            if (model.CanManage && model.Working is null)
            {
                await SaveFromSheet();
            }
        };

        AutomationProperties.SetAutomationId(descriptionField, "ProjectDescriptionField");
        descriptionField.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) =>
        {
            if (!showing)
            {
                model.DraftDescription = descriptionField.Value;
            }
        });

        assignments.Body = PageParts.Column(
            Styles.Text("Choose bots for new chats and moves. Leave all unchecked to allow any bot. Existing chats stay as they are.", "DvTextSecondary"),
            filter,
            choices);
        filter.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) => ShowBots(choosing: false));
        var results = new ScrollViewer
        {
            Content = pickerRows,
            HorizontalScrollMode = ScrollMode.Disabled,
            HorizontalContentAlignment = HorizontalAlignment.Stretch,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            IsTabStop = false,
        };
        pickerFilter.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) =>
        {
            results.ChangeView(null, 0, null, disableAnimation: true);
            ShowBots(choosing: true);
        });
        var pickerBody = new Grid { RowSpacing = Tokens.Number("DvSpace3") };
        pickerBody.RowDefinitions.Add(new() { Height = GridLength.Auto });
        pickerBody.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        Grid.SetRow(results, 1);
        pickerBody.Children.Add(pickerFilter);
        pickerBody.Children.Add(results);
        picker = new Sheet
        {
            Title = "New project chat",
            BodyScrolls = true,
            Body = pickerBody,
            InitialFocus = pickerFilter,
        };
        sections.RegisterPropertyChangedCallback(Tabs.ActiveProperty, (_, _) => ShowSection());

        AutomationProperties.SetAutomationId(instructionsField, "ProjectInstructionsField");
        instructionsField.RegisterPropertyChangedCallback(TextArea.ValueProperty, (_, _) =>
        {
            if (!showing)
            {
                model.UpdateDraftInstructions(instructionsField.Value);
            }
        });

        cancelEditButton.Click += (_, _) =>
        {
            model.CancelEditing();
            Refresh();
        };
        saveButton.Click += async (_, _) => await SaveFromSheet();
        keepEditingButton.Click += (_, _) =>
        {
            model.KeepEditing();
            Refresh();
        };
        discardButton.Click += (_, _) => DiscardEdits();
        keepProjectButton.Click += (_, _) =>
        {
            model.CancelRemove();
            Refresh();
        };
        removeProjectButton.Click += async (_, _) => await Run(model.Remove);
        keepFileButton.Click += (_, _) =>
        {
            model.KeepFile();
            Refresh();
        };
        removeFileButton.Click += async (_, _) =>
        {
            if (model.RemovingFile is { } file)
            {
                var pending = model.RemoveFile(file);
                model.KeepFile();
                Refresh();
                await pending;
                Refresh();
            }
        };

        editSheet = new Sheet
        {
            Title = "Edit project",
            Body = PageParts.SheetBody(projectNameField, descriptionField, assignments, instructionsField, editNote),
            Actions = PageParts.Row(cancelEditButton, saveButton),
            InitialFocus = projectNameField,
            Closing = AskBeforeDiscard,
        };
        AutomationProperties.SetAutomationId(editSheet, "EditProjectSheet");

        discardDialog = new Dialog
        {
            Title = "Discard changes?",
            Body = discardBody,
            Actions = PageParts.Row(keepEditingButton, discardButton),
            InitialFocus = keepEditingButton,
        };
        moveDialog = new Dialog
        {
            Title = ProjectViewModel.MoveHere,
            Body = movableRows,
        };
        var removeBody = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        removeBody.Children.Add(Styles.Text(ProjectViewModel.RemoveQuestion, "DvTextParagraph"));
        removeBody.Children.Add(removeProblem);
        removeDialog = new Dialog
        {
            Body = removeBody,
            Actions = PageParts.Row(keepProjectButton, removeProjectButton),
            InitialFocus = keepProjectButton,
        };
        removeFileDialog = new Dialog
        {
            Body = Styles.Text(ProjectViewModel.RemoveFileQuestion, "DvTextParagraph"),
            Actions = PageParts.Row(keepFileButton, removeFileButton),
            InitialFocus = keepFileButton,
        };

        Watch(editSheet, () =>
        {
            if (model.Editing)
            {
                model.CancelEditing();
            }
        });
        Watch(discardDialog, () =>
        {
            if (model.ConfirmingDiscard)
            {
                model.KeepEditing();
            }
        });
        Watch(moveDialog, model.StopMoving);
        Watch(removeDialog, model.CancelRemove);
        Watch(removeFileDialog, model.KeepFile);

        layout.Body.Add(header);
        layout.Body.Add(statusNote);
        layout.Body.Add(statePanel);
        description.MaxLines = 2;
        description.TextTrimming = TextTrimming.CharacterEllipsis;
        layout.Body.Add(description);
        layout.Body.Add(sections);
        layout.Body.Add(bodyPanel);
        layout.Body.Add(picker);
        layout.Body.Add(editSheet);
        layout.Body.Add(discardDialog);
        layout.Body.Add(moveDialog);
        layout.Body.Add(removeDialog);
        layout.Body.Add(removeFileDialog);

        Unloaded += (_, _) => model.Cancel();
        Content = layout;
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => ProjectViewModel.Title;

    #endregion

    #region Private Methods

    protected override async Task Opened(RouteMatch<Type> route)
    {
        if (route.GuidParameter("ProjectId") is not { } projectId)
        {
            model.Absent();
            Refresh();
            return;
        }

        await model.Open(projectId);
        Refresh();
    }

    private void Refresh()
    {
        if (updating)
        {
            return;
        }

        updating = true;
        try
        {
            RefreshView();
        }
        finally
        {
            updating = false;
        }
    }

    private void RefreshView()
    {
        var ready = model.State is ProjectScreenState.Ready;
        header.Title = ready ? model.Name : "Project";
        editButton.Visibility = ready && model.CanManage ? Visibility.Visible : Visibility.Collapsed;
        moreMenu.Visibility = ready && model.CanManage ? Visibility.Visible : Visibility.Collapsed;
        statePanel.Visibility = ready ? Visibility.Collapsed : Visibility.Visible;
        statusNote.Visibility = ready ? Visibility.Visible : Visibility.Collapsed;
        sections.Visibility = bodyPanel.Visibility = ready ? Visibility.Visible : Visibility.Collapsed;
        description.Visibility = ready && model.Description.Length > 0 && sections.Active != "brief"
            ? Visibility.Visible
            : Visibility.Collapsed;

        statusNote.Text = model.Editing || model.ConfirmingRemove ? null : model.Working ?? model.Problem;
        statusNote.Kind = model.Working is null ? NoteKind.Danger : NoteKind.Info;

        statePanel.Children.Clear();
        if (!ready)
        {
            if (model.State is ProjectScreenState.Loading)
            {
                statePanel.Children.Add(PageParts.Waiting(ProjectViewModel.Loading));
            }
            else if (model.State is ProjectScreenState.Missing)
            {
                statePanel.Children.Add(Missing());
            }
            else
            {
                statePanel.Children.Add(Failed(ProjectViewModel.LoadFailedTitle, model.LoadProblem, model.Load));
            }

            ShowDialogs();
            return;
        }

        showing = true;
        try
        {
            if (projectNameField.Value != model.DraftName)
            {
                projectNameField.Value = model.DraftName;
            }

            if (descriptionField.Value != model.DraftDescription)
            {
                descriptionField.Value = model.DraftDescription;
            }

            if (instructionsField.Value != model.DraftInstructions)
            {
                instructionsField.Value = model.DraftInstructions;
            }
        }
        finally
        {
            showing = false;
        }

        var idle = model.Working is null;
        saveButton.IsEnabled = model.CanManage && idle;
        cancelEditButton.IsEnabled = idle;
        keepEditingButton.IsEnabled = idle;
        discardButton.IsEnabled = idle;
        keepProjectButton.IsEnabled = idle;
        removeProjectButton.IsEnabled = model.CanManage && idle;
        keepFileButton.IsEnabled = idle;
        removeFileButton.IsEnabled = model.CanManage && idle;
        editNote.Text = model.Working ?? model.Problem;
        editNote.Kind = model.Working is null ? NoteKind.Danger : NoteKind.Info;
        discardBody.Text = ProjectViewModel.DiscardQuestion(model.Name);
        removeProblem.Text = model.Working ?? model.Problem;
        removeProblem.Kind = model.Working is null ? NoteKind.Danger : NoteKind.Info;
        removeDialog.Title = ProjectViewModel.RemoveTitle(model.Name);
        removeFileDialog.Title = model.RemovingFile is { } file
            ? ProjectViewModel.RemoveTitle(file.File.Name)
            : string.Empty;

        ShowMovable();
        ShowDialogs();

        // Keep the control that opened a dialog alive, so closing it can return the focus there.
        if (model.Editing || model.ConfirmingDiscard || model.MovingConversations
            || model.ConfirmingRemove || model.RemovingFile is not null)
        {
            return;
        }

        description.Text = model.Description;
        sections.Items = [new("chats", "Chats"), new("files", $"Files ({model.Files.Count})"), new("brief", "Brief")];
        ShowSection();
    }

    private void ShowSection()
    {
        bodyPanel.Children.Clear();
        description.Visibility = model.Description.Length > 0 && sections.Active != "brief"
            ? Visibility.Visible
            : Visibility.Collapsed;
        switch (sections.Active)
        {
            case "files":
                ShowFiles();
                break;
            case "brief":
                ShowInstructions();
                break;
            default:
                ShowConversations();
                break;
        }
    }

    private void ShowDialogs()
    {
        Open(editSheet, model.Editing);
        Open(discardDialog, model.ConfirmingDiscard);
        Open(moveDialog, model.MovingConversations);
        Open(removeDialog, model.ConfirmingRemove);
        Open(removeFileDialog, model.RemovingFile is not null);
    }

    private void ShowInstructions()
    {
        if (model.Description.Length > 0)
        {
            bodyPanel.Children.Add(Selectable(model.Description));
        }

        bodyPanel.Children.Add(PageParts.CardTitle("Instructions"));
        var instructions = model.Instructions;
        bodyPanel.Children.Add(string.IsNullOrWhiteSpace(instructions)
            ? Styles.Text(ProjectViewModel.NoInstructions, "DvTextSecondary")
            : Selectable(instructions));

        bodyPanel.Children.Add(PageParts.CardTitle("Project bots"));
        if (model.AssignedBots.Count == 0)
        {
            bodyPanel.Children.Add(Styles.Text("Any active bot"));
            return;
        }

        var assigned = model.AssignedBots.ToHashSet();
        var team = model.FindBots(string.Empty, choosing: false).Where(bot => assigned.Contains(bot.Id)).ToList();
        bodyPanel.Children.Add(BotRows(team, BotLabel));
        if (assigned.Count > team.Count)
        {
            bodyPanel.Children.Add(Styles.Text("Some assigned bots are unavailable.", "DvTextSecondary"));
        }
    }

    private void ShowConversations()
    {
        var active = model.ActiveBots;
        var start = new Button
        {
            Content = "New chat",
            Kind = ButtonKind.Primary,
            IsEnabled = model.Working is null,
            Visibility = active.Count > 0 ? Visibility.Visible : Visibility.Collapsed,
        };
        AutomationProperties.SetAutomationId(start, "NewProjectChat");
        start.Click += async (_, _) =>
        {
            if (active.Count == 1)
            {
                await Run(() => model.Start(active[0].Id));
                return;
            }

            pickerFilter.Value = string.Empty;
            ShowBots(choosing: true);
            picker.Open = true;
        };
        var move = new Button { Content = "Move here", IsEnabled = model.Working is null };
        AutomationProperties.SetName(move, ProjectViewModel.MoveHere);
        move.Click += (_, _) =>
        {
            model.StartMoving();
            Refresh();
        };
        if (active.Count == 1)
        {
            var bot = active[0];
            var action = $"Chat with {bot.Name}";
            var words = new TextBlock
            {
                Text = action,
                TextWrapping = TextWrapping.Wrap,
                MaxLines = 2,
                TextTrimming = TextTrimming.CharacterEllipsis,
                VerticalAlignment = VerticalAlignment.Center,
            };
            start.Content = Beside(Portrait(bot, 32), words);
            AutomationProperties.SetName(start, action);
            AutomationProperties.SetHelpText(start, $"New project chat with @{bot.Handle}");
        }

        bodyPanel.Children.Add(PageParts.Row(start, move));
        if (active.Count == 0)
        {
            var problem = model.AssignedBots.Count == 0 ? ProjectViewModel.NoBot : "No assigned bot is active.";
            bodyPanel.Children.Add(Styles.Text(problem, "DvTextSecondary"));
        }

        if (model.Threads.Count == 0)
        {
            bodyPanel.Children.Add(Styles.Text("Chats share the brief and files. Each has its own history.", "DvTextSecondary"));
            return;
        }

        foreach (var thread in model.Threads)
        {
            bodyPanel.Children.Add(ConversationCard(thread));
        }
    }

    private void ShowBots(bool choosing)
    {
        var rows = choosing ? pickerRows : choices;
        var bots = model.FindBots((choosing ? pickerFilter : filter).Value, choosing);
        rows.Children.Clear();
        if (bots.Count > 0)
        {
            rows.Children.Add(BotRows(bots, choosing ? ChatChoice : Assignment));
        }

        if (!choosing)
        {
            foreach (var id in model.SelectedBots.Where(id => !model.Bots.Any(bot => bot.Id == id)))
            {
                var missing = new CheckItem("Unavailable bot");
                missing.Show(true);
                missing.Changed += selected =>
                {
                    model.SelectBot(id, selected);
                    UpdateSelection();
                };
                rows.Children.Add(missing);
            }

            UpdateSelection();
        }

        if (rows.Children.Count == 0)
        {
            rows.Children.Add(Styles.Text("No matching bots.", "DvTextSecondary"));
        }
    }

    private ListCard ChatChoice(BotSummary bot)
    {
        var modelName = Styles.Text(bot.Model, "DvTextCaption");
        modelName.TextWrapping = TextWrapping.NoWrap;
        modelName.TextTrimming = TextTrimming.CharacterEllipsis;
        var card = new ListCard { Title = bot.Name, Facts = $"@{bot.Handle}", Status = modelName, Leading = Portrait(bot) };
        card.Opened += async () =>
        {
            picker.Open = false;
            await Run(() => model.Start(bot.Id));
        };
        return card;
    }

    private CheckItem Assignment(BotSummary bot)
    {
        var check = new CheckItem($"{BotName(bot)} @{bot.Handle}") { Content = BotLabel(bot) };
        check.Show(model.SelectedBots.Contains(bot.Id));
        check.Changed += selected =>
        {
            model.SelectBot(bot.Id, selected);
            UpdateSelection();
        };
        return check;
    }

    private static string BotName(BotSummary bot) => bot.Status is "active" ? bot.Name : $"{bot.Name} (paused)";

    private Grid BotLabel(BotSummary bot)
    {
        var handle = Styles.Text($"@{bot.Handle}", "DvTextCaption");
        handle.TextWrapping = TextWrapping.NoWrap;
        handle.TextTrimming = TextTrimming.CharacterEllipsis;
        var label = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Children = { Styles.Text(BotName(bot)), handle } };
        return Beside(Portrait(bot), label);
    }

    private static Grid Beside(Avatar portrait, FrameworkElement content)
    {
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        Grid.SetColumn(content, 1);
        row.Children.Add(portrait);
        row.Children.Add(content);
        return row;
    }

    private static StackPanel BotRows(IReadOnlyList<BotSummary> bots, Func<BotSummary, FrameworkElement> make)
    {
        var rows = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        var window = new ListWindow<BotSummary>(bot => bot.Id.ToString()) { StartAtBeginning = true, Most = 30, Step = 30 };
        window.Show(bots);
        Show();
        return rows;

        void Show(int? focusIndex = null)
        {
            rows.Children.Clear();
            if (window.Earlier > 0)
            {
                AddPage("Previous bots", forward: false);
            }

            foreach (var bot in window.Shown)
            {
                rows.Children.Add(make(bot));
            }

            if (window.Later > 0)
            {
                AddPage("Next bots", forward: true);
            }

            var item = focusIndex is int index ? rows.Children[index + (window.Earlier > 0 ? 1 : 0)] : null;
            if (item is null && !OperatingSystem.IsBrowser())
            {
                return;
            }

            rows.DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                // Rebuilding the browser nodes after moving focus would remove the focused node.
                SemanticTree.PutBack(rows);
                item?.StartBringIntoView();
                if (item is ListCard card)
                {
                    card.FocusLink();
                }
                else if (item is Control control)
                {
                    control.Focus(FocusState.Keyboard);
                }
            });
        }

        void AddPage(string label, bool forward)
        {
            var button = new Button { Content = label };
            button.Click += (_, _) =>
            {
                // The final window can overlap the preceding one. Land on the first new bot.
                var previousEnd = window.Earlier + window.Shown.Count;
                _ = forward ? window.ShowLater() : window.ShowEarlier();
                Show(forward ? previousEnd - window.Earlier : 0);
            };
            rows.Children.Add(button);
        }
    }

    private void UpdateSelection() => assignments.Summary = model.SelectedBots.Count switch
    {
        0 => "Any active bot",
        1 => model.Bots.FirstOrDefault(bot => model.SelectedBots.Contains(bot.Id))?.Name ?? "Unavailable bot",
        var count => $"{count} bots selected",
    };

    private void ShowFiles()
    {
        bodyPanel.Children.Add(Styles.Text("Everyone in this space can read these files. Bots can use them in project chats.", "DvTextSecondary"));
        Button? add = null;
        if (model.CanManage)
        {
            add = new Button
            {
                Kind = ButtonKind.Primary,
                Content = ProjectViewModel.AddFile,
                IsEnabled = model.Working is null,
            };
            add.Click += async (_, _) => await Run(AddFile);
        }

        if (add is not null)
        {
            bodyPanel.Children.Add(add);
        }
        if (model.Files.Count == 0)
        {
            bodyPanel.Children.Add(Styles.Text(ProjectViewModel.NoFiles, "DvTextSecondary"));
            return;
        }

        foreach (var file in model.Files)
        {
            bodyPanel.Children.Add(FileRow(file));
        }
    }

    private void ShowMovable()
    {
        movableRows.Children.Clear();
        if (model.Movable.Count == 0)
        {
            movableRows.Children.Add(Styles.Text(ProjectViewModel.NoMovable, "DvTextSecondary"));
            return;
        }

        foreach (var thread in model.Movable)
        {
            var label = model.ThreadLabel(thread);
            var move = new Button { Content = "Move", IsEnabled = model.Working is null };
            AutomationProperties.SetName(move, ProjectViewModel.MoveToProjectLabel(label));
            move.Click += async (_, _) => await Run(() => model.MoveIn(thread.Id));
            var row = ChatRow(thread, label);
            row.Trailing = move;
            movableRows.Children.Add(row);
        }
    }

    private Grid FileRow(ProjectFileResponse file)
    {
        var canDownload = model.Delivers || OperatingSystem.IsBrowser();
        var row = new Grid
        {
            ColumnSpacing = Tokens.Number("DvSpace2"),
            MinHeight = Targets.Minimum,
        };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        if (canDownload)
        {
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        }

        if (model.CanManage)
        {
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        }

        var icon = new Icon { NameOfIcon = IconName.File, VerticalAlignment = VerticalAlignment.Center };
        var name = Styles.Text(file.File.Name);
        name.TextWrapping = TextWrapping.NoWrap;
        name.TextTrimming = TextTrimming.CharacterEllipsis;
        name.VerticalAlignment = VerticalAlignment.Center;
        var size = Styles.Text(Words.Size(file.File.Size), "DvTextCaption");
        size.WhenShownOrRethemed(() => size.Foreground = Tokens.Brush(size, "DvText2"));
        size.VerticalAlignment = VerticalAlignment.Center;
        var details = BotParts.Column(null, name, size);
        details.VerticalAlignment = VerticalAlignment.Center;
        ToolTipService.SetToolTip(name, file.File.Name);
        var column = 0;
        Grid.SetColumn(icon, column++);
        Grid.SetColumn(details, column++);
        row.Children.Add(icon);
        row.Children.Add(details);

        if (canDownload)
        {
            var download = new IconButton
            {
                Icon = IconName.Download,
                Label = ProjectViewModel.DownloadLabel(file),
                IsEnabled = model.Working is null,
            };
            download.Click += async (_, _) =>
            {
                Func<Task> work = model.Delivers
                    ? () => model.Download(file)
                    : () => Link.Download(model.DownloadAddress(file.File.Id));
                await Run(work);
            };
            Grid.SetColumn(download, column++);
            row.Children.Add(download);
        }

        if (model.CanManage)
        {
            var remove = new IconButton
            {
                Icon = IconName.Remove,
                Label = ProjectViewModel.RemoveFileLabel(file),
                IsEnabled = model.Working is null,
            };
            remove.Click += (_, _) =>
            {
                model.AskRemoveFile(file);
                Refresh();
            };
            Grid.SetColumn(remove, column);
            row.Children.Add(remove);
        }

        return row;
    }

    private Avatar Portrait(BotSummary bot, int size = 48) => new()
    {
        BotName = bot.Name,
        Hue = BotIdentity.Hue(bot.Id),
        ImageUrl = model.BotImageAddress(bot.Avatar?.FileId),
        Size = size,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private ListCard ChatRow(ThreadSummary thread, string label)
    {
        var bot = model.Bots.FirstOrDefault(candidate => candidate.Id == thread.BotId);
        return new ListCard
        {
            Title = label,
            Facts = string.IsNullOrWhiteSpace(thread.Title) ? null : bot?.Name,
            Leading = bot is null ? new Icon { NameOfIcon = IconName.Conversation, VerticalAlignment = VerticalAlignment.Center } : Portrait(bot),
        };
    }

    private ListCard ConversationCard(ThreadSummary thread)
    {
        var label = model.ThreadLabel(thread);
        var card = ChatRow(thread, label);
        card.LinkAutomationId = "ProjectChatRow";
        card.Status = Styles.Text(thread.LastActivityAt.ToLocalTime().ToString("d", CultureInfo.CurrentCulture), "DvTextCaption");
        card.Opened += () => navigator.NavigateTo(thread is { IsMain: false, ProjectId: { } projectId }
            ? Addresses.ProjectChat(projectId, thread.BotId, thread.Id)
            : Addresses.Conversation(thread.Id));
        if (model.CanMoveOut(thread.Id))
        {
            card.Trailing = More(thread.Id, label);
        }

        return card;
    }

    private Menu More(Guid threadId, string label)
    {
        var menu = new Menu
        {
            Label = "More",
            AccessibleLabel = $"More for {label}",
            TriggerIcon = IconName.More,
            ShowTriggerLabel = false,
        };
        menu.Items.Add(TaskItem(IconName.Project, ProjectViewModel.MoveOutLabel, () => model.MoveOut(threadId)));
        return menu;
    }

    private MenuItem TaskItem(IconName icon, string label, Func<Task> work)
    {
        var item = MenuItem.Marked(icon, label);
        item.IsEnabled = model.Working is null;
        item.Selected += async (_, _) => await Run(work);
        return item;
    }

    private bool AskBeforeDiscard()
    {
        if (model.Editing && model.HasChanges)
        {
            model.CancelEditing();
            Refresh();
            return false;
        }

        return true;
    }

    private void DiscardEdits()
    {
        model.Discard();
        updating = true;
        try
        {
            Open(discardDialog, false);
            Open(editSheet, false);
        }
        finally
        {
            updating = false;
        }

        Refresh();
        editButton.TakeFocus();
    }

    private Task SaveFromSheet() => Run(model.Save);

    private async Task Run(Func<Task> work)
    {
        var pending = work();
        Refresh();
        await pending;
        Refresh();
    }

    private void Watch(Dialog dialog, Action closed)
    {
        dialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (updating || dialog.Open)
            {
                return;
            }

            closed();
            Refresh();
        });
    }

    private static void Open(Dialog dialog, bool open)
    {
        if (dialog.Open != open)
        {
            dialog.Open = open;
        }
    }

    private static TextBlock Selectable(string text)
    {
        var block = Styles.Text(text, "DvTextParagraph");
        block.IsTextSelectionEnabled = true;
        return block;
    }

    private static EmptyState Missing() => new()
    {
        Title = ProjectViewModel.MissingTitle,
        Cause = ProjectViewModel.MissingCause,
        ActionLabel = ProjectViewModel.MissingAction,
        ActionHref = Addresses.Projects,
    };

    private EmptyState Failed(string title, string? cause, Func<Task> retry)
    {
        var failed = new EmptyState
        {
            Title = title,
            Cause = string.IsNullOrWhiteSpace(cause) ? title : cause,
            ActionLabel = ProjectViewModel.TryAgain,
        };
        failed.Action += async (_, _) =>
        {
            var pending = retry();
            Refresh();
            await pending;
            Refresh();
        };
        return failed;
    }

    private Task AddFile() => model.ChooseFiles(PickedFiles.ChooseAll);

    #endregion
}
