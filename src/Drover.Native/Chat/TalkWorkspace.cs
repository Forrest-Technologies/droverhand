namespace Drover.Native.Chat;

/// <summary>
/// The workspace as it is drawn: the crew, the main conversation with the chosen bot, and what is open beside it.
/// A narrow window shows one at a time; a wide one shows the crew beside the conversation; a wider one shows the
/// rail beside the main conversation. It draws what its view model says and decides nothing itself.
/// </summary>
internal sealed class TalkWorkspace : Grid
{
    #region Private Fields

    private readonly SessionGate gate = new();

    private readonly Grid shell = new();

    private readonly Border listBox = new();

    private readonly PaneDivider crewDivider;

    private readonly PaneDivider railDivider;

    private readonly ColumnDefinition crewColumn = new();

    private readonly ColumnDefinition crewDividerColumn = new();

    private readonly ColumnDefinition mainColumn = new();

    private readonly ColumnDefinition railDividerColumn = new();

    private readonly ColumnDefinition railColumn = new();

    private double? preferredCrewWidth;

    private double? preferredRailWidth;

    private readonly Grid mainBox = new();

    private readonly Border railBox = new();

    private readonly Border listHeader = new();

    private readonly ContentPresenter crewNotice = new();

    private readonly CrewList crew = new();

    private readonly ConversationSearch search = new();

    private readonly TextBlock crewHeading = Styles.Text("Conversations", "DvTextH1");

    private readonly Border listFooter = new();

    private readonly AccountMenu crewAccount = new()
    {
        HorizontalAlignment = HorizontalAlignment.Right,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly PhoneNav dock = new();

    private readonly NavLink[] footerLinks =
    [
        new("Projects", Addresses.Projects),
        new("Bots", Addresses.Bots),
        new("Tools", Addresses.Tools),
    ];

    private readonly Border mainHeader = new();

    private readonly Grid mainHeaderRow = new() { ColumnSpacing = Tokens.Number("DvSpace1") };

    private readonly IconLink back = new() { Icon = IconName.ArrowLeft, Label = "Back to conversations", Address = Addresses.Home };

    private readonly Avatar head = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock title = Styles.Text(null, "DvTextH3");

    private readonly PlainButton botSettings = new() { HoverFill = null, Radius = null, Padding = new(0) };

    private readonly Badge paused = new() { Text = "Paused", Kind = BadgeKind.Warn };

    private readonly ContentPresenter more = new() { VerticalAlignment = VerticalAlignment.Center };

    // The side chats, one press away beside the menu, which also holds them. Below the phone breakpoint the button
    // stands down and the menu is the way, so the bot's name keeps its room.
    private readonly IconButton sideChats = new() { Icon = IconName.SideChats, Label = "Side chats", VerticalAlignment = VerticalAlignment.Center };

    // A live call with the bot. It shows wherever a spoken message can be recorded or a model can hold a call.
    private readonly IconButton callButton = new() { Icon = IconName.Phone, Label = VoiceWords.Call, VerticalAlignment = VerticalAlignment.Center, Visibility = Visibility.Collapsed };

    // The same call with the bot's live face. It shows beside Call for a bot that has one.
    private readonly IconButton videoCallButton = new() { Icon = IconName.Camera, Label = VoiceWords.VideoCall, VerticalAlignment = VerticalAlignment.Center, Visibility = Visibility.Collapsed };

    private readonly CallViewModel call;

    private readonly CallSurface callSurface;

    private readonly CallSurface sideCallSurface;

    private readonly ContentPresenter mainBody = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch, VerticalContentAlignment = VerticalAlignment.Stretch };

    private readonly Border railHeader = new();

    private readonly IconLink railUp = new();

    private readonly TextBlock railBot = Styles.Text(null, "DvTextCaption");

    private readonly Menu sideActions = new()
    {
        TriggerIcon = IconName.More,
        Label = "More",
        AccessibleLabel = "More side chat actions",
        ShowTriggerLabel = false,
        Visibility = Visibility.Collapsed,
    };

    private readonly MenuItem deleteSideChatItem = MenuItem.Marked(IconName.Remove, "Delete side chat", removes: true, opensFlyout: true);

    // The bot has one screen, whichever conversation it works in, so a side chat offers the same way to it the main
    // conversation does, under the same name.
    private readonly MenuItem sideScreenItem = MenuItem.Marked(IconName.Screen, "Screen");

    private Dialog? deleteSideChatDialog;

    private readonly TextBlock deleteSideChatQuestion = Styles.Text(null, "DvTextParagraph");

    private readonly Button confirmSideChatDelete = new() { Content = "Delete side chat", Kind = ButtonKind.Danger };

    private readonly TextBlock railTitle = Styles.Text(null);

    private readonly IconButton sideCallButton = new()
    {
        Icon = IconName.Phone,
        Label = VoiceWords.Call,
        VerticalAlignment = VerticalAlignment.Center,
        Visibility = Visibility.Collapsed,
    };

    private readonly IconButton sideVideoCallButton = new()
    {
        Icon = IconName.Camera,
        Label = VoiceWords.VideoCall,
        VerticalAlignment = VerticalAlignment.Center,
        Visibility = Visibility.Collapsed,
    };

    private readonly ContentPresenter railBody = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch, VerticalContentAlignment = VerticalAlignment.Stretch };

    private readonly TalkViewModel model;

    private readonly ConversationSaver saver = Pieces.Make<ConversationSaver>();

    private BotNotifyMenu? menu;

    private Guid? menuBot;

    private string? menuItems;
    private MenuItem? sideContextItem;
    private string? sideContextLabel;

    // The menu's ways beside the conversation, by the view each opens, so the one that is open can say so without the
    // menu being made again while it closes from that very choice.
    private readonly List<(Func<SideView?, bool> IsOpen, MenuItem Item)> menuWays = [];

    private string? mainShown;

    private ConversationPane? mainPane;

    private string? railShown;

    private string? crewShown;

    private AccessibilityView? crewHeadingView;

    private AutomationHeadingLevel? titleHeadingLevel;

    private string? botSettingsName;

    private string? railBoxName;

    private (double Width, bool Rail, string At, bool WideRail, bool Project, double? CrewWidth, double? RailWidth, ThemeFile Theme, bool Black, Visibility Call, Visibility VideoCall, bool HasMenu)? fitState;

    private bool drawQueued;

    private bool focusClose;

    // The rail was closed from the keyboard: the focus goes back to the way that opened it, once it is drawn.
    private bool focusOpener;

    private bool endingHiddenCall;

    #endregion

    #region Constructors

    public TalkWorkspace(TalkViewModel model)
    {
        this.model = model;
        call = Pieces.Make<CallViewModel>(this);
        callSurface = new(call);
        sideCallSurface = new(call);
        crewDivider = new(shell, "Resize the crew sidebar", () => crewColumn.ActualWidth, ResizeCrew, growsLeft: false);
        railDivider = new(shell, "Resize the right panel", () => railColumn.ActualWidth, ResizeRail, growsLeft: true);
        shell.ColumnDefinitions.Add(crewColumn);
        shell.ColumnDefinitions.Add(crewDividerColumn);
        shell.ColumnDefinitions.Add(mainColumn);
        shell.ColumnDefinitions.Add(railDividerColumn);
        shell.ColumnDefinitions.Add(railColumn);
        BuildList();
        BuildMain();
        BuildRail();
        SetColumn(crewDivider, 1);
        SetColumn(mainBox, 2);
        SetColumn(railDivider, 3);
        SetColumn(railBox, 4);
        shell.Children.Add(listBox);
        shell.Children.Add(crewDivider);
        shell.Children.Add(mainBox);
        shell.Children.Add(railDivider);
        shell.Children.Add(railBox);
        gate.Body = shell;
        Children.Add(gate);

        model.PropertyChanged += (_, _) => QueueDraw();
        call.PropertyChanged += (_, _) => QueueDraw();
        Loaded += async (_, _) => await call.Open();
        model.RailCloseFocusRequested += () =>
        {
            focusClose = true;
            QueueDraw();
        };
        model.RailOpenerFocusRequested += _ =>
        {
            focusOpener = true;
            QueueDraw();
        };
        railBox.KeyDown += CloseRailOnEscape;
        railUp.Click += (_, _) => model.ReturnToProject();
        SizeChanged += (_, _) => FitOrDraw();
        this.WhenShownOrRethemed(Paint);
        Draw();
    }

    #endregion

    #region Properties

    /// <summary>Raised when the words for the window's title changed.</summary>
    public event Action? TitleChanged;

    #endregion

    #region Public Methods

    /// <summary>The workspace is left for another screen: a call under way is hung up.</summary>
    public async Task Leave() => await call.DisposeAsync();

    #endregion

    #region Building

    private void BuildList()
    {
        var word = Styles.Text("DroverHand", "DvTextH3");
        word.CharacterSpacing = (int)Tokens.Dictionary["DvTracking"];
        word.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetHeadingLevel(word, AutomationHeadingLevel.None);
        var wordmark = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2"), VerticalAlignment = VerticalAlignment.Center };
        wordmark.Children.Add(new DroverMark { VerticalAlignment = VerticalAlignment.Center });
        wordmark.Children.Add(word);
        Bar(listHeader, wordmark);

        // The crew is the page's heading on the start page of a narrow window. It is read out and takes no room.
        crewHeading.Opacity = 0;
        crewHeading.Height = 0;
        var crewColumn = new StackPanel();
        crewColumn.Children.Add(crewHeading);
        crewColumn.Children.Add(crewNotice);
        crewColumn.Children.Add(search);
        crewColumn.Children.Add(crew);
        search.ActiveChanged += QueueDraw;
        var crewScroll = new ScrollViewer
        {
            Content = crewColumn,
            Padding = new(Tokens.Number("DvSpace2")),
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollMode = ScrollMode.Disabled,
            IsTabStop = false,
        };
        AutomationProperties.SetName(crewScroll, "Crew");
        AutomationProperties.SetLandmarkType(crewScroll, AutomationLandmarkType.Navigation);

        // The links stand on their own columns and the account on the last, so the two can never overlap.
        var footer = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        foreach (var _ in footerLinks)
        {
            footer.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        }

        footer.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        footer.RowDefinitions.Add(new() { Height = GridLength.Auto });
        footer.RowDefinitions.Add(new() { Height = GridLength.Auto });
        footer.RowSpacing = Tokens.Number("DvSpace1");
        foreach (var link in footerLinks)
        {
            link.Padding = new(Tokens.Number("DvSpace1"), 0, Tokens.Number("DvSpace1"), 0);
            SetColumn(link, footer.Children.Count);
            footer.Children.Add(link);
        }

        SetColumn(crewAccount, footerLinks.Length);
        footer.Children.Add(crewAccount);
        listFooter.Child = footer;
        listFooter.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        listFooter.BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0);

        var column = new Grid();
        column.RowDefinitions.Add(new() { Height = GridLength.Auto });
        column.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        column.RowDefinitions.Add(new() { Height = GridLength.Auto });
        column.RowDefinitions.Add(new() { Height = GridLength.Auto });
        SetRow(crewScroll, 1);
        SetRow(listFooter, 2);
        SetRow(dock, 3);
        column.Children.Add(listHeader);
        column.Children.Add(crewScroll);
        column.Children.Add(listFooter);
        column.Children.Add(dock);
        listBox.Child = column;
    }

    private void BuildMain()
    {
        title.TextWrapping = TextWrapping.NoWrap;
        title.TextTrimming = TextTrimming.CharacterEllipsis;
        title.VerticalAlignment = VerticalAlignment.Center;
        paused.VerticalAlignment = VerticalAlignment.Center;

        // The name gets the remaining width and can trim before it pushes the menu out of the header. The menu holds
        // every way to what opens beside the conversation, on every width; the side chats also have a button of their
        // own beside it where there is the room, since a person goes there often.
        var auto = GridLength.Auto;
        var bot = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        bot.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        bot.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        SetColumn(title, 1);
        bot.Children.Add(head);
        bot.Children.Add(title);
        botSettings.Content = bot;
        botSettings.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        botSettings.Click += (_, _) => model.OpenBotSettings();

        GridLength[] widths = [auto, new(1, GridUnitType.Star), auto, auto, auto, auto, auto];
        foreach (var width in widths)
        {
            mainHeaderRow.ColumnDefinitions.Add(new() { Width = width });
        }

        mainHeaderRow.RowDefinitions.Add(new() { Height = auto });
        mainHeaderRow.RowDefinitions.Add(new() { Height = auto });

        AutomationProperties.SetAutomationId(back, "TalkBack");
        AutomationProperties.SetAutomationId(botSettings, "TalkBotSettings");
        AutomationProperties.SetAutomationId(sideChats, "TalkSideChats");
        AutomationProperties.SetAutomationId(callButton, "TalkCall");
        AutomationProperties.SetAutomationId(videoCallButton, "TalkVideoCall");
        sideChats.Click += (_, _) => OpenSideChats();
        callButton.Click += async (_, _) => await StartCall(video: false);
        videoCallButton.Click += async (_, _) => await StartCall(video: true);
        FrameworkElement[] parts = [back, botSettings, paused, callButton, videoCallButton, sideChats, more];
        foreach (var part in parts)
        {
            SetColumn(part, mainHeaderRow.Children.Count);
            mainHeaderRow.Children.Add(part);
        }

        Bar(mainHeader, mainHeaderRow);

        mainBox.RowDefinitions.Add(new() { Height = GridLength.Auto });
        mainBox.RowDefinitions.Add(new() { Height = GridLength.Auto });
        mainBox.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        var yard = new Yard();
        SetRowSpan(yard, mainBox.RowDefinitions.Count);
        SetRow(callSurface, 1);
        callSurface.FitTo(mainBox, mainHeader);
        SetRow(mainBody, mainBox.RowDefinitions.Count - 1);
        mainBox.Children.Add(yard);
        mainBox.Children.Add(mainHeader);
        mainBox.Children.Add(callSurface);
        mainBox.Children.Add(mainBody);
        AutomationProperties.SetLandmarkType(mainBox, AutomationLandmarkType.Main);
    }

    private void BuildRail()
    {
        railBot.TextTrimming = railTitle.TextTrimming = TextTrimming.CharacterEllipsis;
        railBot.TextWrapping = railTitle.TextWrapping = TextWrapping.NoWrap;
        railTitle.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        AutomationProperties.SetHeadingLevel(railTitle, AutomationHeadingLevel.Level1);
        AutomationProperties.SetAutomationId(sideCallButton, "SideChatCall");
        AutomationProperties.SetAutomationId(sideVideoCallButton, "SideChatVideoCall");
        sideCallButton.Click += async (_, _) => await StartSideCall(video: false);
        sideVideoCallButton.Click += async (_, _) => await StartSideCall(video: true);
        sideActions.Trigger.Fill = sideActions.Trigger.Line = null;
        sideActions.Trigger.Padding = Tokens.Space("DvSpace1", "DvSpace1");
        sideActions.Trigger.MinWidth = Targets.Minimum;
        sideActions.Items.Add(SaveItem(ConversationSaver.JsonLabel, ExportFormats.Json, side: true));
        sideActions.Items.Add(SaveItem(ConversationSaver.MarkdownLabel, ExportFormats.Markdown, side: true));
        deleteSideChatItem.Selected += (_, _) => model.AskToDeleteOpenSideChat();
        sideScreenItem.Selected += (_, _) =>
        {
            if (model.Shown is { } shown)
            {
                model.OpenSide(Addresses.Screen(shown.Id));
            }
        };

        // The bot and the title each get the full space between actions, including in a narrow side chat.
        var heading = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Children = { railBot, railTitle } };
        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        FrameworkElement[] parts = [railUp, heading, sideCallButton, sideVideoCallButton, sideActions];
        foreach (var part in parts)
        {
            SetColumn(part, row.Children.Count);
            row.Children.Add(part);
        }

        Bar(railHeader, row);

        var column = new Grid();
        column.RowDefinitions.Add(new() { Height = GridLength.Auto });
        column.RowDefinitions.Add(new() { Height = GridLength.Auto });
        column.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        SetRow(sideCallSurface, 1);
        sideCallSurface.FitTo(column, railHeader);
        SetRow(railBody, 2);
        column.Children.Add(railHeader);
        column.Children.Add(sideCallSurface);
        column.Children.Add(railBody);
        railBox.Child = column;
        AutomationProperties.SetLandmarkType(railBox, AutomationLandmarkType.Custom);
    }

    private Dialog BuildDeleteSideChatDialog()
    {
        var keep = new Button { Content = "Keep it" };
        keep.Click += (_, _) => model.KeepSideChat();
        confirmSideChatDelete.Click += async (_, _) => await model.DeleteSideChat();
        keep.Padding = confirmSideChatDelete.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        var actions = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        actions.Children.Add(keep);
        actions.Children.Add(confirmSideChatDelete);
        return new Dialog
        {
            Title = "Delete this side chat",
            Body = deleteSideChatQuestion,
            Actions = actions,
            InitialFocus = keep,
            Closing = () =>
            {
                model.KeepSideChat();
                return !model.DeletingSideChat;
            },
        };
    }

    private static void Bar(Border bar, FrameworkElement content)
    {
        bar.Child = content;
        bar.Padding = Tokens.Space("DvSpace3", "DvSpace1");
        bar.BorderThickness = new(0, 0, 0, Tokens.Number("DvBorder"));
        content.VerticalAlignment = VerticalAlignment.Center;
    }

    private static FacetLink NewSideChatLink() => new()
    {
        HoverFill = "DvBg3",
        Ink = "DvEmber",
        HoverInk = "DvEmber",
        FontSize = Tokens.Number("DvText13"),
        HorizontalAlignment = HorizontalAlignment.Left,
        HorizontalContentAlignment = HorizontalAlignment.Center,
        Padding = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), 0),
    };

    #endregion

    #region Drawing

    // The screen is drawn once for everything that changed since it was last drawn.
    private void QueueDraw()
    {
        if (!drawQueued)
        {
            drawQueued = true;
            DispatcherQueue.TryEnqueue(DrawWhenQueued);
        }
    }

    private void DrawWhenQueued()
    {
        if (drawQueued)
        {
            Draw();
        }
    }

    // The page for another address takes the workspace over, and its size is given again, often before the draw
    // queued for that address has run. That draw is done then, so what the address shows is made before the columns
    // are shown and hidden for it, and not while one of them is collapsed.
    private void FitOrDraw()
    {
        if (drawQueued)
        {
            Draw();
        }
        else
        {
            Fit();
        }
    }

    private void Draw()
    {
        drawQueued = false;
        DrawCrew();
        DrawMain();
        DrawRail();
        KeepCallOnScreen();
        DrawSideChatDelete();
        Fit();
        TitleChanged?.Invoke();

        if (focusClose)
        {
            focusClose = false;
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, railUp.TakeFocus);
        }

        if (focusOpener)
        {
            focusOpener = false;
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, FocusOpener);
        }
    }

    private void DrawSideChatDelete()
    {
        sideActions.Visibility = Shown(model.Side is SideView.Chat && model.SidePane?.ThreadId is not null);
        var callUsesSideChat = call.InCall && call.ThreadId == model.SidePane?.ThreadId;
        if (model.OffersScreen && !sideActions.Items.Contains(sideScreenItem))
        {
            // In the order of the alphabet, the screen comes after the two saves and before deleting, which stays last.
            sideActions.Items.Insert(sideActions.Items.Count - (sideActions.Items.Contains(deleteSideChatItem) ? 1 : 0), sideScreenItem);
        }
        else if (!model.OffersScreen)
        {
            sideActions.Items.Remove(sideScreenItem);
        }

        // The context action leads the side chat's menu, and is made again when what it does changes.
        var context = model.Side is SideView.Chat && model.SidePane is { OffersContext: true } pane ? pane.ContextLabel : null;
        if (context != sideContextLabel)
        {
            if (sideContextItem is not null)
            {
                sideActions.Items.Remove(sideContextItem);
            }

            sideContextItem = context is null ? null : ContextItem(context, side: true);
            sideContextLabel = context;
            if (sideContextItem is not null)
            {
                sideActions.Items.Insert(0, sideContextItem);
            }
        }

        if (model.CanDeleteOpenSideChat && !callUsesSideChat && !sideActions.Items.Contains(deleteSideChatItem))
        {
            sideActions.Items.Add(deleteSideChatItem);
        }
        else if (!model.CanDeleteOpenSideChat || callUsesSideChat)
        {
            sideActions.Items.Remove(deleteSideChatItem);
        }

        confirmSideChatDelete.IsEnabled = !model.DeletingSideChat;
        var name = model.SideChatToDelete;
        if (name is not null && deleteSideChatDialog is null)
        {
            deleteSideChatDialog = BuildDeleteSideChatDialog();
            Children.Add(deleteSideChatDialog);
        }

        if (deleteSideChatDialog is not null)
        {
            deleteSideChatQuestion.Text = name is null ? null : $"Everything in “{name}” will be permanently deleted.";
            deleteSideChatDialog.Open = name is not null;
        }
    }

    private void KeepCallOnScreen()
    {
        if (!call.Active || call.ThreadId is not { } threadId)
        {
            return;
        }

        var mainThread = model.MainPane?.ThreadId;
        var sideThread = model.Side is SideView.Chat or SideView.New ? model.SidePane?.ThreadId : null;
        if (threadId == mainThread || threadId == sideThread)
        {
            return;
        }

        if (call.InCall && !endingHiddenCall)
        {
            _ = EndHiddenCall();
        }
        else if (!call.InCall)
        {
            call.Close();
        }
    }

    private async Task EndHiddenCall()
    {
        endingHiddenCall = true;
        try
        {
            await call.HangUp();
            call.Close();
        }
        finally
        {
            endingHiddenCall = false;
        }
    }

    private void DrawCrew()
    {
        var ready = model.NotReady is WorkspaceState.Ready;
        var headingView = model.At is "crew" ? AccessibilityView.Content : AccessibilityView.Raw;
        if (crewHeadingView != headingView)
        {
            crewHeadingView = headingView;
            AutomationProperties.SetAccessibilityView(crewHeading, headingView);
        }

        search.Visibility = Shown(ready);
        crew.Visibility = Shown(ready && !search.IsActive);

        if (ready)
        {
            crew.PictureOf = model.PictureOf;
            crew.Update(model.Crew, model.Shown?.Id, model.WorkingBots, model.ForYou, model.Handoffs);
        }

        // A narrow window shows what stands in for the workspace in the list; a wide one shows it in the main area.
        var key = ready ? null : NoticeKey();
        if (key != crewShown)
        {
            crewShown = key;
            crewNotice.Content = key is null ? null : NotReady();
        }
    }

    private void DrawMain()
    {
        var shown = model.Shown;
        var conversation = model.NotReady is WorkspaceState.Ready && !model.FormerMissing && shown is not null && model.Address.FormerThreadId is null;
        mainHeader.Visibility = Shown(conversation);

        var key = conversation ? "pane" : NoticeKey();
        if (key != mainShown)
        {
            mainShown = key;
            if (conversation)
            {
                mainPane ??= new ConversationPane();
                mainPane.Model = model.MainPane;
                mainBody.Content = mainPane;
            }
            else
            {
                mainPane?.Model = null;
                mainBody.Content = Centered(NotReady());
            }
        }
        else if (conversation && mainPane is not null)
        {
            mainPane.Model = model.MainPane;
        }

        if (!conversation || shown is null)
        {
            return;
        }

        head.BotName = shown.Name;
        head.Hue = BotIdentity.Hue(shown.Id);
        head.ImageUrl = model.PictureOf(shown);
        head.State = model.MainPane?.LookState ?? AvatarState.Rest;
        title.Text = shown.Name;
        var settingsName = $"Open {shown.Name} settings";
        if (botSettingsName != settingsName)
        {
            botSettingsName = settingsName;
            AutomationProperties.SetName(botSettings, settingsName);
        }

        var headingLevel = model.At is "main" ? AutomationHeadingLevel.Level1 : AutomationHeadingLevel.Level2;
        if (titleHeadingLevel != headingLevel)
        {
            titleHeadingLevel = headingLevel;
            AutomationProperties.SetHeadingLevel(title, headingLevel);
        }
        paused.Visibility = Shown(ChatRows.IsPaused(shown));
        sideChats.Label = model.SideChatsLabel;
        callButton.Visibility = Shown(call.OffersCall && model.MainPane is { ReadOnly: false });
        videoCallButton.Visibility = Shown(callButton.Visibility is Visibility.Visible && call.OffersVideoWith(shown));
        callSurface.ThreadId = model.MainPane?.ThreadId;
        DrawMenu(shown);
    }

    // Calls the bot of the main conversation. A call the server would not take is said on the call's surface.
    private async Task StartCall(bool video)
    {
        if (model.Shown is { } shown && model.MainPane is { } pane)
        {
            await call.Start(shown, pane.ThreadId, video);
        }
    }

    private async Task StartSideCall(bool video)
    {
        if (model.Shown is not { } shown || model.SidePane is not { } pane)
        {
            return;
        }

        var threadId = await pane.OpenForCall();
        var stillShown = model.Shown?.Id == shown.Id
            && ReferenceEquals(model.SidePane, pane)
            && model.Side is SideView.Chat or SideView.New;
        if (threadId is { } thread && stillShown)
        {
            await call.Start(shown, thread, video);
        }
    }

    // Every way to what opens beside the conversation, with the saves: the one place they are, on every width. The
    // way to the side chats says how many there are.
    private void DrawMenu(BotSummary shown)
    {
        var items = $"{model.OffersScreen}|{model.SideChatsLabel}|{model.MainPane?.OffersContext}|{model.MainPane?.ContextLabel}";
        if (menu is not null && menuBot == shown.Id && items == menuItems)
        {
            menu.Bot = shown;
            MarkOpenWay();
            return;
        }

        (IconName Mark, string Label, string Address, Func<SideView?, bool> IsOpen)[] wanted =
        [
            (IconName.Tool, "Activity", Addresses.Activity(shown.Id), side => side is SideView.Activity),
            (IconName.File, "Summary", Addresses.Summary(shown.Id), side => side is SideView.Summary),
            (IconName.Memory, "Memory", Addresses.Memory(shown.Id), side => side is SideView.Memory),
            (IconName.Thought, "Initiative", Addresses.Initiative(shown.Id), _ => false),
            .. model.OffersScreen
                ? [(IconName.Screen, "Screen", Addresses.Screen(shown.Id), side => side is SideView.Screen)]
                : Array.Empty<(IconName, string, string, Func<SideView?, bool>)>(),
            (IconName.Attach, "Files", Addresses.Files(shown.Id), side => side is SideView.Files),
            (IconName.SideChats, model.SideChatsLabel, Addresses.SideChats(shown.Id), side => side is SideView.List or SideView.New or SideView.Chat),
        ];

        // A different bot gets a menu of its own, which asks afresh whether that bot may notify the person.
        if (menu is null || menuBot != shown.Id)
        {
            menu = new() { VerticalAlignment = VerticalAlignment.Center };
            menu.Trigger.Fill = menu.Trigger.Line = null;
            menu.Trigger.Padding = Tokens.Space("DvSpace1", "DvSpace1");
            more.Content = menu;
        }

        (menuBot, menuItems) = (shown.Id, items);
        menuWays.Clear();
        menuWays.AddRange(wanted.Select(way => (way.IsOpen, Item(way.Mark, way.Label, way.Address))));

        // The ways and the saves are one list in the order of the alphabet, so one is found by its name.
        (string Label, MenuItem Item)[] listed =
        [
            .. wanted.Zip(menuWays, (way, made) => (way.Label, made.Item)),
            (ConversationSaver.MarkdownLabel, SaveItem(ConversationSaver.MarkdownLabel, ExportFormats.Markdown)),
            (ConversationSaver.JsonLabel, SaveItem(ConversationSaver.JsonLabel, ExportFormats.Json)),
            .. model.MainPane is { OffersContext: true } pane
                ? [(pane.ContextLabel, ContextItem(pane.ContextLabel, side: false))]
                : Array.Empty<(string, MenuItem)>(),
        ];
        menu.Items = [.. listed.OrderBy(item => item.Label, StringComparer.CurrentCultureIgnoreCase).Select(item => item.Item)];
        menu.Bot = shown;
        MarkOpenWay();
    }

    private void OpenSideChats()
    {
        if (model.Shown is { } shown)
        {
            model.OpenSide(Addresses.SideChats(shown.Id));
        }
    }

    private MenuItem Item(IconName mark, string label, string address)
    {
        var item = MenuItem.Marked(mark, label);
        item.Selected += (_, _) => model.OpenSide(address);
        return item;
    }

    // The item of what is open beside the conversation says so, as the rail's own header names it for the eye.
    private void MarkOpenWay()
    {
        foreach (var (isOpen, item) in menuWays)
        {
            var status = isOpen(model.Side) ? "Open" : string.Empty;
            if (AutomationProperties.GetItemStatus(item) != status)
            {
                AutomationProperties.SetItemStatus(item, status);
            }
        }
    }

    // Clearing the context is how a conversation a provider refuses to read goes on; the same place puts it back.
    private MenuItem ContextItem(string label, bool side)
    {
        var item = MenuItem.Marked(label == ChatRows.RestoreContextLabel ? IconName.Regenerate : IconName.Close, label);
        item.Selected += async (_, _) =>
        {
            if ((side ? model.SidePane : model.MainPane) is { } pane)
            {
                await pane.ChangeContext();
            }
        };
        return item;
    }

    private MenuItem SaveItem(string label, string format, bool side = false)
    {
        var item = MenuItem.Marked(IconName.Download, label);
        item.Selected += async (_, _) =>
            await saver.Save((side ? model.SidePane : model.MainPane)?.ThreadId, format, PlatformFiles.SaveText);
        return item;
    }

    private void DrawRail()
    {
        if (!model.CanShowRail || model.Shown is not { } shown)
        {
            railShown = null;
            railBody.Content = null;
            return;
        }

        if (railBoxName != model.RailName)
        {
            railBoxName = model.RailName;
            AutomationProperties.SetName(railBox, model.RailName);
        }
        railUp.Icon = model.RailCloses ? IconName.Close : IconName.ArrowLeft;
        railUp.Label = model.OpenProjectId is not null ? "Back to project" : model.RailCloses ? model.CloseRailName : model.AllSideChatsName;
        sideActions.AccessibleLabel = model.OpenProjectId is not null ? "More project chat actions" : "More side chat actions";
        railUp.Address = model.OpenProjectId is null ? model.RailUp(shown.Id) : null;
        AutomationProperties.SetAutomationId(railUp, model.OpenProjectId is null ? string.Empty : "ProjectChatBack");
        railBot.Text = model.Side is SideView.Work ? model.WorkName : shown.Name;
        railTitle.Text = model.SideTitle;
        var callPane = model.Side is SideView.Chat or SideView.New ? model.SidePane : null;
        var offersCall = callPane is { ReadOnly: false, Loading: false, LoadFailed: false, Missing: false };
        sideCallButton.Visibility = Shown(call.OffersCall && offersCall);
        sideVideoCallButton.Visibility = Shown(call.OffersCall && offersCall && call.OffersVideoWith(shown));
        sideCallSurface.ThreadId = offersCall ? callPane?.ThreadId : null;

        // What is beside the conversation is made again for a different bot, and a conversation for a different one.
        var pane = model.Side is SideView.Work ? model.WorkPane : model.SidePane;
        var key = $"{model.Side}:{shown.Id}:{System.Runtime.CompilerServices.RuntimeHelpers.GetHashCode(pane)}:{model.WorkNotice is not null}";
        if (key != railShown)
        {
            railShown = key;
            railBody.Content = Beside(shown);
        }

        Tell(shown);
    }

    private FrameworkElement Beside(BotSummary shown) => model.Side switch
    {
        SideView.Summary => new SummaryPanel(),
        SideView.Screen => Screen(),
        SideView.Activity => new ActivityPanel(),
        SideView.Memory => new MemoryRail(),
        SideView.Files => new ExchangedFiles(),
        SideView.Work when model.WorkNotice is { } notice => Body(Empty(notice)),
        SideView.Work => new ConversationPane { Model = model.WorkPane },
        SideView.List => SideChats(shown),
        _ => new ConversationPane { Model = model.SidePane },
    };

    private ScreenPanel Screen()
    {
        var screen = new ScreenPanel();
        screen.HandedBack += (_, toolCallId) => model.HandedBack(toolCallId);
        return screen;
    }

    // Each thing beside the conversation is told what the screen now says: the bot, and what tells it to read again.
    private void Tell(BotSummary shown)
    {
        switch (railBody.Content)
        {
            case SummaryPanel summary:
                (summary.Bot, summary.Version) = (shown, model.SummaryVersion);
                break;
            case ScreenPanel screen:
                (screen.Bot, screen.Takeover) = (shown, model.HeldTakeover);
                break;
            case ActivityPanel activity:
                (activity.Bot, activity.Bots, activity.RunId, activity.Version) = (shown, model.Bots!, model.Address.ActivityRunId, model.ActivityVersion);
                break;
            case MemoryRail memory:
                (memory.Bot, memory.Version) = (shown, model.ConversationVersion);
                break;
            case ExchangedFiles files:
                (files.Bot, files.Version) = (shown, model.ConversationVersion);
                break;
            case ScrollViewer { Content: StackPanel { Tag: nameof(SideChatList) } column }:
                TellSideChats(column, shown);
                break;
        }
    }

    private ScrollViewer SideChats(BotSummary shown)
    {
        var hint = Styles.Text(null, "DvTextSecondary");
        var hintBox = new Border { Child = hint, Padding = Tokens.Space("DvSpace3", "DvSpace2") };
        var chats = new SideChatList();
        chats.LoadMoreRequested += () => _ = model.LoadMoreSideChats();
        chats.DeleteRequested += model.AskToDeleteSideChat;

        var add = NewSideChatLink();
        var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        content.Children.Add(new Icon { NameOfIcon = IconName.Plus, VerticalAlignment = VerticalAlignment.Center });
        content.Children.Add(new TextBlock
        {
            Text = "New side chat",
            FontSize = add.FontSize,
            VerticalAlignment = VerticalAlignment.Center,
        });
        add.Content = content;
        AutomationProperties.SetName(add, "New side chat");

        var column = new StackPanel { Tag = nameof(SideChatList), Spacing = Tokens.Number("DvSpace1") };
        column.Children.Add(hintBox);
        column.Children.Add(chats);
        column.Children.Add(add);
        TellSideChats(column, shown);
        return Body(column);
    }

    private void TellSideChats(StackPanel column, BotSummary shown)
    {
        ((TextBlock)((Border)column.Children[0]).Child).Text = model.SideChatsHint;
        var chats = (SideChatList)column.Children[1];
        var listed = model.SideChats;
        chats.Visibility = Shown(listed.Count > 0 || model.LoadingSideChats || model.SideChatsProblem is not null);
        // Keep the loading state through the row update so a completed page can advance the window.
        chats.LoadingMore |= model.LoadingSideChats;
        chats.Chats = listed;
        chats.HasMore = model.HasMoreSideChats;
        chats.LoadingMore = model.LoadingSideChats;
        chats.Problem = model.SideChatsProblem;
        ((FacetLink)column.Children[2]).Address = Addresses.NewSideChat(shown.Id);
    }

    private static ScrollViewer Body(FrameworkElement content) => new()
    {
        Content = content,
        Padding = new(Tokens.Number("DvSpace2")),
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        IsTabStop = false,
    };

    #endregion

    #region What Stands In For The Workspace

    private string? NoticeKey() => model.Notice is { } notice ? $"{notice.Title}|{notice.Cause}" : model.NotReady.ToString();

    private FrameworkElement NotReady()
    {
        if (model.Notice is { } notice)
        {
            return Empty(notice);
        }

        var hint = Styles.Text(TalkViewModel.LoadingHint, "DvTextSecondary");
        AutomationProperties.SetLiveSetting(hint, AutomationLiveSetting.Polite);
        return new Border { Child = hint, Padding = Tokens.Space("DvSpace3", "DvSpace2") };
    }

    private EmptyState Empty(EmptyNotice notice)
    {
        var empty = new EmptyState { Title = notice.Title, Cause = notice.Cause, ActionLabel = notice.ActionLabel, ActionHref = notice.ActionHref };
        if (notice.ActionHref is null)
        {
            empty.Action += async (_, _) => await model.Retry();
        }

        return empty;
    }

    private static Border Centered(FrameworkElement content)
    {
        content.HorizontalAlignment = HorizontalAlignment.Center;
        content.VerticalAlignment = VerticalAlignment.Center;
        return new() { Child = content, Padding = new(Tokens.Number("DvSpace4")) };
    }

    #endregion

    #region Keyboard

    // Escape closes what is beside the conversation. A key something inside took for itself, as a dialog does, or a
    // composer with text inside the rail, is left alone; other rail fields and a menu's list do not count as a draft.
    private void CloseRailOnEscape(object sender, KeyRoutedEventArgs key)
    {
        if (key.Key is not VirtualKey.Escape || key.Handled || InComposerWithContent(key))
        {
            return;
        }

        if (model.CloseRailFromKeyboard())
        {
            key.Handled = true;
        }
    }

    private bool InComposerWithContent(KeyRoutedEventArgs key)
    {
        var current = (XamlRoot is { } root ? FocusManager.GetFocusedElement(root) as DependencyObject : null)
            ?? key.OriginalSource as DependencyObject;
        var hasContent = false;
        while (current is not null)
        {
            switch (current)
            {
                case TextBox box when box.Text.Length > 0:
                case PasswordBox password when password.Password.Length > 0:
                    hasContent = true;
                    break;
                case Composer:
                    return hasContent;
            }

            current = VisualTreeHelper.GetParent(current);
        }

        return false;
    }

    // The way that opened the rail is the conversation's menu, which holds every way to what opens beside it.
    private void FocusOpener()
    {
        if (menu?.Trigger is { } opener)
        {
            Pieces.FocusWhenShown(opener, opener.TakeFocus);
        }
    }

    #endregion

    #region Fitting The Window

    // Which of the three stand side by side follows the window's width, and on a narrow one where the person is.
    private void Fit()
    {
        var width = ActualWidth;
        if (width <= 0)
        {
            return;
        }

        var state = (
            width,
            model.CanShowRail,
            model.At,
            model.HasWideRail,
            model.OpenProjectId is not null,
            preferredCrewWidth,
            preferredRailWidth,
            ThemeTokens.Current,
            ThemeTokens.Black,
            callButton.Visibility,
            videoCallButton.Visibility,
            menu is not null);
        if (fitState == state)
        {
            return;
        }

        fitState = state;

        var crewBeside = width >= (double)Styles.Dictionary["DvBreakCrew"];
        var railBeside = width >= (double)Styles.Dictionary["DvBreakRail"];
        var rail = model.CanShowRail;
        var at = model.At;
        var project = rail && model.OpenProjectId is not null;
        var showList = !project && (crewBeside || at is "crew");
        var showMain = !project && (crewBeside ? !rail || railBeside || at is not "side" : at is "main");
        var showRail = rail && (railBeside || at is "side");
        var splitCrew = showList && (showMain || showRail);
        var splitRail = showMain && showRail;
        var dividerWidth = Tokens.Number("DvSpace2");
        var space = width - (splitCrew ? dividerWidth : 0) - (splitRail ? dividerWidth : 0);
        var mainMinimum = (double)Styles.Dictionary["DvConversationMin"];
        var railMinimum = (double)Styles.Dictionary["DvRailMin"];
        var listDefault = Tokens.Number("DvListWidth");
        var listWidth = splitCrew ? Math.Clamp(preferredCrewWidth ?? listDefault, Tokens.Number("DvColumnMin"),
            space - (showMain ? mainMinimum : railMinimum) - (splitRail ? railMinimum : 0)) : 0;
        var railDefault = model.HasWideRail ? (space - listDefault) / 2 : Tokens.Number("DvRailWidth");
        var railWidth = splitRail ? Math.Clamp(preferredRailWidth ?? railDefault, railMinimum,
            space - listWidth - mainMinimum) : 0;

        listBox.Visibility = Shown(showList);
        Show(mainBox, showMain);
        Show(railBox, showRail);
        Show(crewDivider, splitCrew);
        Show(railDivider, splitRail);

        var star = new GridLength(1, GridUnitType.Star);
        crewColumn.Width = !showList ? new(0) : splitCrew ? new(listWidth) : star;
        crewDividerColumn.Width = new(splitCrew ? dividerWidth : 0);
        mainColumn.Width = showMain ? star : new(0);
        railDividerColumn.Width = new(splitRail ? dividerWidth : 0);
        railColumn.Width = !showRail ? new(0) : splitRail ? new(railWidth) : star;

        // The account takes a row of its own only when the links and the account do not fit in this theme.
        crewAccount.FitLabel((splitCrew ? listWidth : width) - listFooter.Padding.Left - listFooter.Padding.Right);
        var compactCrew = splitCrew && !FooterFitsOneRow(listWidth);
        SetRow(crewAccount, compactCrew ? 1 : 0);
        SetColumn(crewAccount, compactCrew ? 0 : footerLinks.Length);
        SetColumnSpan(crewAccount, compactCrew ? footerLinks.Length + 1 : 1);
        // On its own row the account starts where the links start, so a row of links that fills the column never
        // pushes it past the edge.
        crewAccount.HorizontalAlignment = compactCrew ? HorizontalAlignment.Left : HorizontalAlignment.Right;
        listFooter.Visibility = Shown(crewBeside);
        dock.Visibility = Shown(!crewBeside);
        back.Visibility = Shown(!crewBeside);
        // An open sidebar can leave as little room as a phone. Keep call controls one press away
        // and the side chats in the menu, where they are available at every width.
        var mainWidth = space - listWidth - railWidth;
        var narrow = mainWidth < (double)Styles.Dictionary["DvBreakPhone"];
        sideChats.Visibility = Shown(!narrow);
        SetRow(paused, narrow ? 1 : 0);
        SetColumn(paused, narrow ? 1 : 2);
        SetColumnSpan(paused, narrow ? mainHeaderRow.ColumnDefinitions.Count - 1 : 1);
        crewNotice.Visibility = Shown(!crewBeside);
        var inline = Tokens.Number(narrow ? "DvSpace2" : "DvSpace3");
        var block = Tokens.Number("DvSpace1");
        head.Size = (int)Tokens.Number(narrow ? "DvAvatar32" : "DvAvatar48");
        var avatarAndGap = head.Size + Tokens.Number("DvSpace2");
        var nameMinimum = Tokens.Number("DvAvatar32");
        mainHeaderRow.ColumnDefinitions[1].MinWidth = avatarAndGap + nameMinimum;
        // Keep the lines under the three bars aligned and leave enough height for a full target.
        listHeader.MinHeight = mainHeader.MinHeight = railHeader.MinHeight =
            Math.Max(Targets.Minimum, head.Size) + (2 * block) + Tokens.Number("DvBorder");
        mainHeader.Padding = new(inline, block, inline, block);
        FitMenu();

        // The paused badge has a separate row in narrow panes, so it takes no width from the name.
        title.MaxWidth = narrow
            ? ChatHeaderLayout.PhoneNameWidth(mainWidth, 2 * inline,
                (mainHeaderRow.ColumnDefinitions.Count - 1) * mainHeaderRow.ColumnSpacing,
                avatarAndGap, nameMinimum,
                [VisibleWidth(back), VisibleWidth(callButton), VisibleWidth(videoCallButton), VisibleWidth(more)])
            : double.PositiveInfinity;
    }

    private bool FooterFitsOneRow(double listWidth)
    {
        var gap = Tokens.Number("DvSpace1");
        var room = listWidth - listFooter.Padding.Left - listFooter.Padding.Right;
        FrameworkElement[] parts = [.. footerLinks, crewAccount];
        var needed = parts.Sum(Wanted) + (gap * (parts.Length - 1));

        return needed <= room;
    }

    private static double VisibleWidth(FrameworkElement part) =>
        part.Visibility is Visibility.Visible ? Wanted(part) : 0;

    private static double Wanted(FrameworkElement part)
    {
        part.Measure(new(double.PositiveInfinity, double.PositiveInfinity));
        return part.DesiredSize.Width;
    }

    private void ResizeCrew(double width)
    {
        var neighborMinimum = (double)Styles.Dictionary[mainBox.Visibility is Visibility.Visible ? "DvConversationMin" : "DvRailMin"];
        var neighborWidth = railDivider.Visibility is Visibility.Visible ? railColumn.Width.Value : 0;
        var available = ActualWidth - crewDividerColumn.Width.Value - railDividerColumn.Width.Value - neighborWidth;
        preferredCrewWidth = Math.Clamp(width, Tokens.Number("DvColumnMin"), available - neighborMinimum);
        Fit();
    }

    private void ResizeRail(double width)
    {
        var available = ActualWidth - crewColumn.Width.Value - crewDividerColumn.Width.Value - railDividerColumn.Width.Value;
        preferredRailWidth = Math.Clamp(width, (double)Styles.Dictionary["DvRailMin"], available - (double)Styles.Dictionary["DvConversationMin"]);
        Fit();
    }

    // On a phone the menu's button is a finger wide: it is the way to what is beside the conversation.
    private void FitMenu()
    {
        if (menu is not null && ActualWidth > 0)
        {
            menu.Trigger.MinWidth = ActualWidth < (double)Styles.Dictionary["DvBreakPhone"] ? Tokens.Number("DvTargetTouch") : Targets.Minimum;
        }
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    // The conversation, the rail and the dividers are landmarks and controls to a screen reader, and each comes back
    // where it stood before. Shown again, each is put back in the browser's tree for assistive technology, which
    // could otherwise keep it hidden there (see SemanticTree).
    private static void Show(FrameworkElement part, bool shown)
    {
        var comesBack = shown && part.Visibility is Visibility.Collapsed;
        part.Visibility = Shown(shown);

        if (comesBack)
        {
            SemanticTree.PutBack(part);
        }
    }

    private void Paint()
    {
        var line = Tokens.Brush(this, "DvLine");
        listBox.Background = railBox.Background = Tokens.Brush(this, "DvBg1");
        mainHeader.Background = Tokens.Brush(this, "DvBg0");
        listHeader.BorderBrush = mainHeader.BorderBrush = railHeader.BorderBrush = listFooter.BorderBrush = line;
        railBot.Foreground = Tokens.Brush(this, "DvText3");
        dock.ShowWhere(Addresses.Home);
        foreach (var link in footerLinks)
        {
            link.ShowWhere(Addresses.Home);
        }
    }

    #endregion
}
