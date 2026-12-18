namespace Drover.Native.Chat;

/// <summary>
/// What was said in a conversation, newest at the foot. While the reader is at the foot the newest message stays
/// in view as text streams in; once they have scrolled up to read, the list stays where they put it. Sending
/// brings the newest message into view wherever they were, and a link to a moment lands on its message.
/// </summary>
public sealed class MessageList : Grid
{
    #region Private Fields

    private const double FramesInAFade = 4;

    private const int EntriesStart = 2;

    private const int EntriesTail = 4;

    private readonly ScrollViewer scroller = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        IsTabStop = true,
    };

    private readonly StackPanel column = new() { Spacing = EntryGap, VerticalAlignment = VerticalAlignment.Bottom };

    private readonly Grid floor = new();

    private readonly StackPanel start = new() { Spacing = Tokens.Number("DvSpace3"), HorizontalAlignment = HorizontalAlignment.Center };

    private readonly Avatar startHead = new() { Size = 96, HorizontalAlignment = HorizontalAlignment.Center };

    private readonly TextBlock startHint = Styles.Text(null);

    // The two ends of the page while the conversation goes on past them. Scrolling toward an end shows more of it;
    // these are the same steps for a keyboard and a screen reader.
    private readonly Button earlier = new() { Content = MessageListViewModel.EarlierLabel, HorizontalAlignment = HorizontalAlignment.Center };

    private readonly JumpButton newest = new();

    private readonly Grid newestRow = new()
    {
        HorizontalAlignment = HorizontalAlignment.Stretch,
        Visibility = Visibility.Collapsed,
    };

    private readonly Grid thinking = new() { ColumnSpacing = Tokens.Number("DvSpace2") };

    private readonly Facet thinkingPlate = new();

    private readonly Avatar thinkingHead = new() { Size = 48, State = AvatarState.Thinking };

    private readonly TextBlock thinkingName = Styles.Text(null, "DvTextBody");

    private readonly LiveStrip live = new();

    private readonly ConversationDisplaySettings display =
        ((App)Application.Current).Services.GetRequiredService<ConversationDisplaySettings>();

    private readonly Badge day = new()
    {
        Wraps = true,
        Margin = new(0, Tokens.Number("DvSpace1"), 0, Tokens.Number("DvSpace1")),
        HorizontalAlignment = HorizontalAlignment.Center,
        VerticalAlignment = VerticalAlignment.Top,
        Visibility = Visibility.Collapsed,
        IsHitTestVisible = false,
    };

    // The run strip has its own row below the scrollable messages.
    private readonly Grid liveEdge = new() { VerticalAlignment = VerticalAlignment.Bottom, HorizontalAlignment = HorizontalAlignment.Stretch };

    private ConversationStyle? thinkingStyle;

    // The older reply whose actions a press showed. A press on another hides them: one at a time.
    private ChatEntry? pinned;

    private readonly FailureLine failure = new();

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote notice = new();

    private readonly SpokenWords spoken = new();

    // One delegate for every refresh, so a message's parameters stay equal while nothing changed in them.
    private readonly Action<Guid> focusAnswer;

    private readonly Func<Guid, bool, Task<string?>> decide;

    private readonly Action<Guid> showMoment;

    private Window? window;

    private MessageListViewModel? model;

    private ChatEntryParameters? parameters;

    private MessageListViewModel? cachedCallbacksFor;

    private Func<Guid, Task>? cachedShowVersion;

    private Func<Guid, Task>? cachedRegenerate;

    private Func<Guid, string, Task>? cachedEdit;

    private Func<Guid, Task>? cachedDelete;

    private Func<Guid, Task>? cachedFork;

    private Func<Guid, string, Task>? cachedChangeText;

    private Func<Guid, string, Task>? cachedReact;

    private string? shownName;

    private (DateTime Date, int Year, string Culture)? shownDay;

    private ImmutableHashSet<Guid> forgotten = [];

    private Guid? shownFailure;

    private Guid? pressedApproval;

    private ImmutableHashSet<Guid> answered = [];

    private bool atFoot = true;

    // Set while a suggested rule collapses, so the foot is not followed and the offset is put back after focus moves.
    private double? keptOffset;

    // A reply being written stops at the top of the view once, when it has grown long enough to reach it, and then
    // leaves the reader where they are. Until then the page follows the foot, as the whole reply is in view. The page
    // only ever moves forward for this: a reply whose top is already above the view keeps following the foot. A reader
    // who scrolls away first is not taken anywhere. The run last taken to is kept so a reply is only ever taken to once.
    private string? replyKey;

    private string? replyRun;

    private bool extendQueued;

    private bool drawQueued;

    private int timestampRefreshVersion;

    private readonly System.Diagnostics.Stopwatch drawn = System.Diagnostics.Stopwatch.StartNew();

    #endregion

    #region Constructors

    public MessageList()
    {
        focusAnswer = callId => FocusAnswer(callId, null, showCard: true);
        decide = Decide;
        showMoment = ShowMoment;
        AutomationProperties.SetAutomationId(scroller, "MessageList");
        BuildStart();
        BuildThinking();
        failure.Retry += async (_, _) => await (model?.Retry() ?? Task.CompletedTask);

        ApplyWidth();
        FitInsets();
        AutomationProperties.SetAutomationId(earlier, "MessageListEarlier");
        AutomationProperties.SetAutomationId(newest, "MessageListNewest");
        earlier.Click += (_, _) => ShowEarlier();
        newest.Click += (_, _) => ShowNewestFromAction();
        column.Children.Add(start);
        column.Children.Add(earlier);
        PreviewKeyDown += JumpKey;
        column.Children.Add(thinking);
        column.Children.Add(failure);
        column.Children.Add(problem);
        column.Children.Add(notice);

        // The column sits at the foot of the view while it is shorter than the view, and grows upward from there.
        floor.Children.Add(column);
        scroller.Content = floor;
        SizeChanged += (_, _) => FitInsets();
        scroller.SizeChanged += (_, _) =>
        {
            floor.MinHeight = scroller.ActualHeight;
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, KeepFoot);
        };
        scroller.ViewChanged += (_, _) =>
        {
            if (keptOffset is { } held)
            {
                Restore(held);
                return;
            }

            atFoot = model is not { Later: > 0 } && scroller.VerticalOffset >= scroller.ScrollableHeight - Tokens.Number("DvFocusWidth");
            if (!atFoot)
            {
                replyKey = null;
            }

            TrackPosition();
            ShowDay();
            Extend();
        };
        column.SizeChanged += (_, _) =>
        {
            KeepFoot();
            TrackPosition();
            ShowDay();
        };

        live.HorizontalAlignment = HorizontalAlignment.Left;
        live.VerticalAlignment = VerticalAlignment.Bottom;
        liveEdge.Children.Add(live);
        liveEdge.Visibility = Visibility.Collapsed;

        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        SetRow(scroller, 1);
        SetRow(newestRow, 2);
        SetRow(liveEdge, 3);
        Children.Add(scroller);
        newestRow.Children.Add(newest);
        newestRow.SizeChanged += (_, _) => RefreshJumpBounds();
        Children.Add(newestRow);
        Children.Add(liveEdge);
        Children.Add(day);
        Children.Add(spoken);
        this.WhenShownOrRethemed(Paint);
        Loaded += (_, _) =>
        {
            window = ((App)Application.Current).MainWindow;
            window?.Activated += WindowActivated;
            display.PropertyChanged += DisplayChanged;
            ApplyWidth();
            QueueDraw();
            ScheduleTimestampRefresh();
        };
        Unloaded += (_, _) =>
        {
            window?.Activated -= WindowActivated;
            display.PropertyChanged -= DisplayChanged;
            timestampRefreshVersion++;
            window = null;
        };
    }

    #endregion

    #region Properties

    internal static double EntryGap => Tokens.Number("DvSpace4");

    // Entries receive the width inside the column's padding. At the normal reading measure the head fits
    // beside the reply, even though that inner width alone is less than the phone breakpoint.
    internal static double WideEntryWidth => (double)Styles.Dictionary["DvBreakPhone"] - (2 * Tokens.Number("DvSpace3"));

    internal LiveStrip RunIndicator => live;

    internal ConversationDisplaySettings Display => display;

    /// <summary>What the list shows: set by the conversation it belongs to.</summary>
    public MessageListViewModel? Model
    {
        get => model;
        set
        {
            if (model is not null)
            {
                model.PropertyChanged -= Changed;
                model.NewestRequested -= ShowNewest;
            }

            if (!ReferenceEquals(model, value))
            {
                pressedApproval = null;
                answered = [];
                pinned?.Unpin();
                pinned = null;
                atFoot = true;
                keptOffset = null;
                replyKey = null;
                replyRun = null;
                shownFailure = null;
                shownDay = null;
                day.Visibility = Visibility.Collapsed;
            }

            model = value;
            ShowNewestAction();

            if (model is not null)
            {
                model.PropertyChanged += Changed;
                model.NewestRequested += ShowNewest;
            }

            Draw();
        }
    }

    /// <summary>How many messages are on the page now, for a bench that measures the list.</summary>
    public int Count => Math.Max(0, column.Children.Count - EntriesStart - EntriesTail);

    #endregion

    #region Public Methods

    /// <summary>
    /// Brings the newest message into view. For when the person sends: they want to see what they wrote,
    /// wherever they had scrolled to. Replies do not call this, so reading further up is never interrupted.
    /// </summary>
    public void ShowNewest()
    {
        atFoot = true;
        model?.SetAwayFromFoot(false);
        replyKey = null;
        QueueDraw();
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, ToFoot);
    }

    // Reveal the actual waiting turn after shrinking the call, without focusing the composer or answering for anyone.
    internal void ReviewRequest()
    {
        var current = model;
        current?.ShowNewest();
        ShowNewest();
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            if (current == model && column.Children.OfType<ChatEntry>().LastOrDefault(entry => entry.HasRequest) is { } request)
            {
                request.Land();
                ShowCard(request);
            }
        });
    }

    /// <summary>Draws what the list has now, without waiting for its next turn. For when it is about to be shown.</summary>
    public void DrawNow() => Draw();

    /// <summary>
    /// Keeps the scroll offset while a suggested rule collapses, including after the collapsed line takes focus.
    /// </summary>
    internal void KeepThisPlace()
    {
        keptOffset = scroller.VerticalOffset;
        atFoot = false;
        replyKey = null;
        scroller.BringIntoViewOnFocusChange = false;
    }

    /// <summary>Puts the scroll offset back after focus moves. The next send follows the foot again.</summary>
    internal void PutBack()
    {
        if (keptOffset is not { } held)
        {
            return;
        }

        Restore(held);
        keptOffset = null;
        scroller.BringIntoViewOnFocusChange = true;
    }

    #endregion

    #region Building

    private void BuildStart()
    {
        startHint.TextAlignment = TextAlignment.Center;
        start.Padding = new(0, Tokens.Number("DvSpace7"), 0, Tokens.Number("DvSpace7"));
        start.Children.Add(startHead);
        start.Children.Add(startHint);
    }

    private void BuildThinking()
    {
        thinkingPlate.VerticalAlignment = VerticalAlignment.Top;
        thinkingPlate.HorizontalAlignment = HorizontalAlignment.Left;
        thinkingPlate.Role = FacetRole.Control;
        thinkingPlate.Children.Add(thinkingHead);
        thinkingHead.VerticalAlignment = VerticalAlignment.Center;
        SetColumn(thinkingName, 1);
        thinkingName.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
        thinkingName.MaxLines = 2;
        thinkingName.TextTrimming = TextTrimming.CharacterEllipsis;
        thinkingName.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetAccessibilityView(thinkingName, AccessibilityView.Raw);
        thinking.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        thinking.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        thinking.SizeChanged += (_, _) => FitThinkingHead();
        LayThinking();
    }

    // Match the head and name of the reply that will take this place, even in a narrow pane on a large screen.
    private void FitThinkingHead()
    {
        var wide = thinking.ActualWidth >= WideEntryWidth;
        thinkingHead.Size = (int)Tokens.Number(wide && thinkingStyle is ConversationStyle.Document
            ? "DvAvatar48" : "DvAvatar32");
    }

    private bool LayThinking()
    {
        var style = display.StyleFor(ThemeTokens.Current.Surfaces.Conversation);
        if (style == thinkingStyle)
        {
            return false;
        }

        thinkingStyle = style;
        var bubbles = style is ConversationStyle.Bubbles;
        thinking.Children.Clear();
        thinkingPlate.Children.Remove(thinkingName);
        thinkingPlate.ColumnDefinitions.Clear();
        SetColumnSpan(thinkingPlate, bubbles ? 2 : 1);
        thinking.Children.Add(thinkingPlate);
        FitThinkingHead();

        if (bubbles)
        {
            thinkingPlate.Padding = Tokens.Space("DvSpace3", "DvSpace1");
            thinkingPlate.ColumnSpacing = Tokens.Number("DvSpace2");
            thinkingPlate.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            thinkingPlate.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            thinkingPlate.Children.Add(thinkingName);
            return true;
        }

        thinkingPlate.Padding = new(Tokens.Number("DvSpace1"));
        thinkingPlate.ColumnSpacing = 0;
        thinking.Children.Add(thinkingName);
        return true;
    }

    // A press showed an older reply's actions: the ones a press showed on another reply go.
    private void WhenPinned(ChatEntry entry)
    {
        if (!ReferenceEquals(pinned, entry))
        {
            pinned?.Unpin();
            pinned = entry;
        }
    }

    #endregion

    #region Drawing

    private void Changed(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (change.PropertyName == nameof(MessageListViewModel.AwayFromFoot))
        {
            ShowNewestAction();
            return;
        }

        QueueDraw();
    }

    // A reply can arrive many words a second, and a reply picked up again arrives all at once. The list is drawn
    // once for all that arrived since it was last drawn, after what the person is doing, and never so soon after
    // the last time that the screen has no moment to show it.
    private async void QueueDraw()
    {
        if (drawQueued)
        {
            return;
        }

        drawQueued = true;
        var rest = TimeSpan.FromMilliseconds(Tokens.Number("DvDur1") / FramesInAFade) - drawn.Elapsed;
        if (rest > TimeSpan.Zero)
        {
            await Task.Delay(rest);
        }

        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, Draw);
    }

    private void Draw()
    {
        drawQueued = false;
        drawn.Restart();

        if (model is not { } list)
        {
            return;
        }

        // A link to a moment moves the page to its message first, so the message is there to land on.
        var moment = list.TakeMoment();
        var shown = list.Shown;
        var answering = AnswerMovingToLedger(shown);
        if (answering is { } just)
        {
            answered = answered.Add(just);
        }

        var held = moment is null ? Hold(shown, answering is not null) : null;
        ApplyWidth();
        if (answering is not null)
        {
            // The old answer button is about to leave the focus tree, before the ledger row is laid out.
            scroller.Focus(FocusState.Programmatic);
        }

        if (list.ReplyStart is var (run, key) && run != replyRun)
        {
            replyRun = run;
            replyKey = atFoot ? key : null;
        }

        if (shownName != list.Name)
        {
            shownName = list.Name;
            AutomationProperties.SetName(scroller, list.Name);
        }

        var with = Parameters(list);

        start.Visibility = Shown(list.IsEmpty);
        startHead.BotName = thinkingHead.BotName = list.BotName;
        startHead.Hue = thinkingHead.Hue = list.BotHue;
        startHead.ImageUrl = thinkingHead.ImageUrl = list.BotPicture;
        startHint.Text = list.StartHint;

        // The messages stand between the hint that opens an empty conversation and what follows the newest of them.
        Keyed.Sync(
            column,
            shown,
            message => message.Key,
            _ => NewEntry(),
            (entry, message) => entry.Show(message, with, list.IsMoment(message), list.IsNewestReply(message)),
            start: EntriesStart,
            tail: EntriesTail);

        earlier.Visibility = Shown(list.HasEarlier);
        ShowNewestAction();

        var styleChanged = LayThinking();
        thinking.Visibility = Shown(list.ShowsThinking);
        thinkingName.Text = list.BotName;
        ShowLive(list);
        ShowFailure(list);
        // A note with nothing to say takes no room between the messages and the foot of the column. How the
        // conversation ended is said after its newest message, so not while the page ends before it.
        var ends = list.Later == 0;
        failure.Visibility = Shown(ends && list.Failure is not null);
        problem.Text = list.Problem;
        problem.Visibility = Shown(ends && !string.IsNullOrWhiteSpace(list.Problem));
        notice.Text = list.Notice;
        notice.Visibility = Shown(ends && !string.IsNullOrWhiteSpace(list.Notice));
        spoken.Say(list.Spoken);
        if (styleChanged)
        {
            Paint();
        }

        held?.Invoke();
        TrackPosition();
        ShowDay();
        if (answering is { } callId)
        {
            pressedApproval = null;
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => FocusAnswer(callId, held));
        }

        if (moment is { } landed)
        {
            // Layout grows right after this draw, so leave the foot now before SizeChanged pulls the list back down.
            atFoot = false;
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => ShowMoment(landed));
        }

        QueueExtend();
    }

    private void ApplyWidth()
    {
        var width = ConversationMeasure.For(display.Width);
        if (column.MaxWidth != width)
        {
            column.MaxWidth = liveEdge.MaxWidth = newestRow.MaxWidth = width;
        }
    }

    // Match the composer's phone inset so Jump, the live edge and the bubbles share one vertical edge on a Duo outer.
    private void FitInsets()
    {
        var phone = ActualWidth > 0 && ActualWidth < (double)Styles.Dictionary["DvBreakPhone"];
        var inline = Tokens.Number(phone ? "DvSpace2" : "DvSpace3");
        var block = Tokens.Number("DvSpace3");
        var jumpBlock = Tokens.Number("DvSpace1");
        column.Padding = new(inline, block, inline, block);
        liveEdge.Padding = new(inline, 0, inline, 0);
        newestRow.Padding = new(inline, jumpBlock, inline, jumpBlock);
    }

    private void DisplayChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs args)
    {
        if (args.PropertyName is nameof(ConversationDisplaySettings.Width)
            or nameof(ConversationDisplaySettings.Layout)
            or nameof(ConversationDisplaySettings.ShowReplyMetrics))
        {
            QueueDraw();
        }
        else if (args.PropertyName is nameof(ConversationDisplaySettings.MessageTimes))
        {
            DispatcherQueue.TryEnqueue(() =>
            {
                QueueDraw();
                ScheduleTimestampRefresh();
            });
        }
    }

    private void ScheduleTimestampRefresh()
    {
        var version = ++timestampRefreshVersion;
        if (IsLoaded && display.MessageTimes is MessageTimeFormat.Relative)
        {
            _ = RefreshRelativeTimestamps(version);
        }
    }

    private async Task RefreshRelativeTimestamps(int version)
    {
        await Task.Delay(TimeSpan.FromSeconds(30));
        DispatcherQueue.TryEnqueue(() =>
        {
            if (version != timestampRefreshVersion)
            {
                return;
            }

            RefreshTimestamps();
            _ = RefreshRelativeTimestamps(version);
        });
    }

    private void WindowActivated(object sender, WindowActivatedEventArgs args)
    {
        if (args.WindowActivationState is WindowActivationState.Deactivated)
        {
            return;
        }

        RefreshTimestamps();
    }

    private void RefreshTimestamps()
    {
        foreach (var entry in column.Children.OfType<ChatEntry>())
        {
            entry.RefreshTimestamps();
        }
    }

    private ChatEntry NewEntry()
    {
        var entry = new ChatEntry();
        entry.Pinned += WhenPinned;
        return entry;
    }

    // What every message is shown with stays the same object while nothing in it changed, so a message that did
    // not change is not looked at again.
    private ChatEntryParameters Parameters(MessageListViewModel list)
    {
        if (!forgotten.SetEquals(list.ForgottenNotes))
        {
            forgotten = [.. list.ForgottenNotes];
        }

        if (!ReferenceEquals(cachedCallbacksFor, list))
        {
            cachedCallbacksFor = list;
            cachedShowVersion = list.ShowVersion;
            cachedRegenerate = list.Regenerate;
            cachedEdit = list.Edit;
            cachedDelete = list.Delete;
            cachedFork = list.Fork;
            cachedChangeText = list.ChangeText;
            cachedReact = list.React;
        }

        var now = new ChatEntryParameters(list.BotName, list.BotHue)
        {
            BotId = list.BotId,
            BotPicture = list.BotPicture,
            BotSheetAddress = list.BotSheetAddress,
            BotSheet = list.BotSheet,
            Asker = list.Asker,
            TimeFormat = display.MessageTimes,
            ShowReplyMetrics = display.ShowReplyMetrics,
            Style = display.StyleFor(ThemeTokens.Current.Surfaces.Conversation),
            RunAddress = list.RunAddress,
            Decide = list.Decide is null ? null : decide,
            SendCard = list.SendCard,
            Forget = list.Forget,
            ForgottenNotes = forgotten,
            MemoryHref = list.MemoryHref,
            Takeovers = list.Takeovers,
            ReadScreen = list.ReadScreen,
            ReadWhole = list.ReadWhole,
            LoadUsage = list.LoadUsage,
            ShowVersion = list.OnShowVersion is null ? null : cachedShowVersion,
            Regenerate = list.OnRegenerate is null ? null : cachedRegenerate,
            Edit = list.OnEdit is null ? null : cachedEdit,
            Steer = list.Asker is null && list.Run is { IsActive: true } ? list.OnSteer : null,
            ActiveRunId = list.Run?.RunId,
            Delete = list.OnDelete is null ? null : cachedDelete,
            Fork = list.OnFork is null ? null : cachedFork,
            ChangeText = list.OnChangeText is null ? null : cachedChangeText,
            React = list.CanReact && list.OnReact is not null ? cachedReact : null,
            Answered = answered,
            FocusAnswer = focusAnswer,
            ShowMessage = showMoment,
            Reply = list.Reply,
        };

        return parameters = now == parameters ? parameters : now;
    }

    private void ShowLive(MessageListViewModel list)
    {
        // The strip has a row of its own only while a run works. A finished run's time is in the bar under the composer.
        live.Work = list.Live;
        liveEdge.Visibility = Shown(list.Live is { Shown: true, EndedAt: null });
    }

    private void ShowFailure(MessageListViewModel list)
    {
        if (list.Failure is not { } failed || list.FailureCause is not { } cause)
        {
            shownFailure = null;
            return;
        }

        if (failed.RunId != shownFailure)
        {
            shownFailure = failed.RunId;
            failure.Tag = failed.RunId;
        }

        failure.Cause = cause;
        failure.BotName = list.BotName;
        failure.Limit = failed.Limit;
        failure.LimitsHref = list.FailureLimitsHref;
        failure.Reported = failed.Reported;
        failure.Retrying = list.Retrying;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private void Paint()
    {
        startHint.Foreground = Tokens.Brush(this, "DvText2");
        var bubbles = thinkingStyle is ConversationStyle.Bubbles;
        thinkingPlate.Fill = bubbles ? Tokens.Brush(this, "DvBg2") : null;
        thinkingPlate.Edge = bubbles ? thinkingPlate.Fill : Tokens.Brush(this, "DvIon");
    }

    #endregion

    #region Scrolling

    // The reader came near an end of the page while the conversation goes on past it: a step more of it is shown,
    // before they reach the end. One view of messages is kept ready each way. Not while the keyboard is on the
    // action at that end: the person there takes each step themselves, and the action stays where they are.
    private void Extend()
    {
        if (model is not { } list || scroller.ViewportHeight <= 0)
        {
            return;
        }

        if (list.CanReachEarlier && scroller.VerticalOffset < scroller.ViewportHeight && !HasFocus(earlier))
        {
            _ = list.ReachEarlier();
        }
        else if (list.Later > 0 && scroller.VerticalOffset > scroller.ScrollableHeight - scroller.ViewportHeight && !HasFocus(newest))
        {
            list.ShowLater();
        }
    }

    private static bool HasFocus(Pressable action) => action.FocusState is not FocusState.Unfocused;

    // After a draw is laid out, the page may still end too near the reader: one step did not fill a view.
    private void QueueExtend()
    {
        if (extendQueued || model is not { } list || (!list.CanReachEarlier && list.Later == 0))
        {
            return;
        }

        extendQueued = true;
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            extendQueued = false;
            Extend();
        });
    }

    private void ShowEarlier()
    {
        _ = model?.ShowEarlier();

        // The action goes when nothing comes before the page; the focus it held stays in the list.
        if (model is { HasEarlier: false } && HasFocus(earlier))
        {
            scroller.Focus(FocusState.Programmatic);
        }
    }

    private void TrackPosition()
    {
        if (model is not { } list)
        {
            return;
        }

        var away = list.Later > 0 || (!atFoot &&
            scroller.ScrollableHeight - scroller.VerticalOffset > Tokens.Number("DvTargetTouch"));
        if (away != list.AwayFromFoot)
        {
            list.SetAwayFromFoot(away);
        }
    }

    private void JumpKey(object sender, KeyRoutedEventArgs key)
    {
        if (key.Handled || model is not { OffersJump: true } || key.Key is not (VirtualKey.End or VirtualKey.Down))
        {
            return;
        }

        if (Down(VirtualKey.Shift) || Down(VirtualKey.Menu)
            || (key.Key == VirtualKey.Down && !Down(VirtualKey.LeftWindows) && !Down(VirtualKey.RightWindows)))
        {
            return;
        }

        // Editors and nested keyboard controls own their own End key.
        var current = key.OriginalSource as DependencyObject;
        while (current is not null && current != scroller && current != this)
        {
            if (current is TextBox or PasswordBox or RichEditBox or Slider or ComboBox or ArrowKeyZone or ChoiceList)
            {
                return;
            }

            current = VisualTreeHelper.GetParent(current);
        }

        key.Handled = true;
        ShowNewestFromAction();
    }

    private static bool Down(VirtualKey key) =>
        Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(key)
            .HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);

    private void ShowNewestFromAction()
    {
        scroller.Focus(FocusState.Programmatic);
        model?.Jump();
    }

    private void ShowNewestAction()
    {
        var before = newestRow.Visibility;
        newest.Show(model);
        newestRow.Visibility = newest.Visibility;
        if (newestRow.Visibility != before)
        {
            RefreshJumpBounds();
        }
    }

    // The browser can place the button before its row moves below the messages. Refresh only that row after layout.
    private void RefreshJumpBounds()
    {
        if (OperatingSystem.IsBrowser() && newestRow.Visibility is Visibility.Visible)
        {
            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low,
                () => SemanticTree.PutBack(newestRow));
        }
    }

    private async Task<string?> Decide(Guid callId, bool approved)
    {
        if (model?.Decide is not { } decide)
        {
            return "The conversation is no longer open.";
        }

        pressedApproval = callId;
        var refusal = await decide(callId, approved);
        if (refusal is not null && pressedApproval == callId)
        {
            pressedApproval = null;
        }

        return refusal;
    }

    private Guid? AnswerMovingToLedger(IReadOnlyList<ChatMessage> shown) =>
        pressedApproval is { } callId
            && shown.Any(message => ContainsCall(message.Ledger, callId) || ContainsCall(message.LedgerAfter, callId))
                ? callId
                : null;

    private void FocusAnswer(Guid callId, Action? restoreReadingPosition, bool showCard = false)
    {
        column.UpdateLayout();
        foreach (var entry in column.Children.OfType<ChatEntry>())
        {
            if (entry.FocusAnsweredCall(callId, showCard ? ShowCard : null))
            {
                break;
            }
        }

        restoreReadingPosition?.Invoke();
    }

    private void ShowCard(FrameworkElement card)
    {
        atFoot = false;
        column.UpdateLayout();
        var offset = MomentViewport.Offset(Top(card), card.ActualHeight, scroller.ViewportHeight, scroller.ScrollableHeight);
        scroller.ChangeView(null, offset, null, disableAnimation: true);
    }

    private static bool ContainsCall(IReadOnlyList<LedgerStep>? steps, Guid callId) =>
        steps?.Any(step => step.Calls.Any(call => call.Id == callId)) is true;

    // What the reader is looking at is held where it is on the screen while the list is drawn: a page that grows
    // above them, a question that becomes a card, or the events that follow an answer all move what comes after.
    // The work is handed back for after the draw, so no frame shows the reader moved. Nothing is held while they
    // follow the foot, or when no message of the page is in view. A person who asked for earlier messages from the
    // action above the page reads on from that action, so it is what is held.
    private Action? Hold(IReadOnlyList<ChatMessage> shown, bool answering)
    {
        if ((atFoot && !answering) || shown.Count == 0)
        {
            return null;
        }

        var view = scroller.VerticalOffset;
        FrameworkElement? reading = HasFocus(earlier)
            ? earlier
            : FirstVisibleStayingEntry(shown, view);

        if (reading is null)
        {
            return null;
        }

        var before = Top(reading) - view;
        return () =>
        {
            column.UpdateLayout();
            if (reading.Parent is not null)
            {
                var offset = Top(reading) - before;
                if (offset - scroller.VerticalOffset is > 0.5 or < -0.5)
                {
                    scroller.ChangeView(null, offset, null, disableAnimation: true);
                }
            }
        };
    }

    private void ShowDay()
    {
        var offset = scroller.VerticalOffset;
        var bottom = offset + scroller.ViewportHeight;
        if (display.ShowReplyMetrics && bottom > offset)
        {
            var end = column.Children.Count - EntriesTail;
            for (var i = FirstVisibleIndexAtOrAfter(offset, end); i < end; i++)
            {
                if (column.Children[i] is not ChatEntry entry || entry.ActualHeight <= 0)
                {
                    continue;
                }

                if (Top(entry) >= bottom)
                {
                    break;
                }

                entry.ShowMetrics();
            }
        }

        var first = atFoot ? null : FirstVisibleDatedEntry(offset, bottom);

        if (first?.Timestamp is { } at)
        {
            var local = at.ToLocalTime();
            var culture = System.Globalization.CultureInfo.CurrentCulture;
            var year = DateTime.Now.Year;
            var stamp = (local.Date, year, culture.Name);
            if (stamp != shownDay)
            {
                shownDay = stamp;
                day.Text = local.ToString(local.Year == year ? "ddd, MMM d" : "MMM d, yyyy", culture);
                day.Visibility = Visibility.Visible;
            }
        }
        else if (shownDay is not null)
        {
            shownDay = null;
            day.Visibility = Visibility.Collapsed;
        }
    }

    private ChatEntry? FirstVisibleStayingEntry(IReadOnlyList<ChatMessage> shown, double view)
    {
        // A streaming reply usually leaves the reader's row in the same slot. Only index a shifted page.
        HashSet<string>? stays = null;
        var end = column.Children.Count - EntriesTail;
        var start = FirstVisibleIndexAtOrAfter(view, end);
        for (var i = start; i < end; i++)
        {
            if (column.Children[i] is ChatEntry entry
                && entry.Tag is string name
                && Top(entry) + entry.ActualHeight > view)
            {
                var slot = i - EntriesStart;
                if (slot < shown.Count && shown[slot].Key == name)
                {
                    return entry;
                }

                stays ??= [.. shown.Select(message => message.Key)];
                if (stays.Contains(name))
                {
                    return entry;
                }
            }
        }

        return null;
    }

    private ChatEntry? FirstVisibleDatedEntry(double offset, double bottom)
    {
        var end = column.Children.Count - EntriesTail;
        var start = FirstVisibleIndexAtOrAfter(offset, end);
        for (var i = start; i < end; i++)
        {
            if (column.Children[i] is not ChatEntry entry || entry.ActualHeight <= 0)
            {
                continue;
            }

            var top = Top(entry);
            if (top >= bottom)
            {
                break;
            }

            if (entry.Timestamp is not null && top + entry.ActualHeight > offset)
            {
                return entry;
            }
        }

        return null;
    }

    // Entries sit in monotonic vertical order inside the column, so binary search finds the first visible entry in
    // O(log N) TransformToVisual calls instead of walking every message on every scroll event.
    private int FirstVisibleIndexAtOrAfter(double offset, int end)
    {
        var low = EntriesStart;
        var high = end;
        while (low < high)
        {
            var mid = low + ((high - low) / 2);
            if (column.Children[mid] is ChatEntry entry && entry.ActualHeight > 0)
            {
                if (Top(entry) + entry.ActualHeight > offset)
                {
                    high = mid;
                }
                else
                {
                    low = mid + 1;
                }
            }
            else
            {
                var probe = mid + 1;
                while (probe < high && (column.Children[probe] is not ChatEntry next || next.ActualHeight <= 0))
                {
                    probe++;
                }

                if (probe < high && column.Children[probe] is ChatEntry measured && Top(measured) + measured.ActualHeight <= offset)
                {
                    low = probe + 1;
                }
                else
                {
                    high = mid;
                }
            }
        }

        return low;
    }

    private ChatEntry? FindEntryFromEnd(string key)
    {
        for (var i = column.Children.Count - EntriesTail - 1; i >= EntriesStart; i--)
        {
            if (column.Children[i] is ChatEntry entry && entry.Tag as string == key)
            {
                return entry;
            }
        }

        return null;
    }

    private double Top(FrameworkElement entry) => entry.TransformToVisual(floor).TransformPoint(new(0, 0)).Y;

    // The column grew or shrank. A reader at the foot stays at the foot, until a reply being written reaches the top of
    // the view; one who scrolled up stays where they are. A suggested rule that is collapsing keeps the offset instead.
    private void Restore(double offset)
    {
        var top = Math.Max(0, Math.Min(offset, scroller.ScrollableHeight));

        if (scroller.VerticalOffset - top is > 0.5 or < -0.5)
        {
            scroller.ChangeView(null, top, null, disableAnimation: true);
        }
    }

    private void KeepFoot()
    {
        if (keptOffset is { } held)
        {
            Restore(held);
            return;
        }

        if (!atFoot)
        {
            return;
        }

        if (replyKey is not null && FindEntryFromEnd(replyKey) is { } reply)
        {
            // The page never moves back by itself. A reply whose top is already above the view, because its words came
            // after work that filled the view or the page was opened in the middle of it, is followed to its end.
            var rest = ReplyViewport.RestAt(scroller.VerticalOffset, Top(reply), scroller.ScrollableHeight,
                Tokens.Number("DvFocusWidth"), out var forget, display.Scrolling);
            if (forget)
            {
                replyKey = null;
            }
            else if (rest is { } top)
            {
                // The reply is long enough to stand at the top of the view: it is put there, and the page stops following.
                (atFoot, replyKey) = (false, null);
                scroller.ChangeView(null, top, null, disableAnimation: true);
                return;
            }
        }

        ToFoot();
    }

    private void ToFoot() => scroller.ChangeView(null, scroller.ScrollableHeight, null, disableAnimation: true);

    // Brings the message a link named into the middle of the view and puts the focus on it, so a keyboard or a
    // screen reader lands there too.
    private void ShowMoment(Guid moment)
    {
        if (column.Children.OfType<ChatEntry>().FirstOrDefault(entry => entry.Tag as string == moment.ToString()) is not { } entry)
        {
            return;
        }

        atFoot = false;
        var offset = MomentViewport.Offset(Top(entry), entry.ActualHeight, scroller.ViewportHeight, scroller.ScrollableHeight);
        scroller.ChangeView(null, offset, null, disableAnimation: true);
        entry.Land();
    }

    #endregion
}
