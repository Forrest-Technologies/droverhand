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

    private readonly ScrollViewer scroller = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Disabled,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        IsTabStop = true,
    };

    private readonly StackPanel column = new() { Spacing = Tokens.Number("DvSpace5"), VerticalAlignment = VerticalAlignment.Bottom };

    private readonly Grid floor = new();

    private readonly StackPanel start = new() { Spacing = Tokens.Number("DvSpace3"), HorizontalAlignment = HorizontalAlignment.Center };

    private readonly Avatar startHead = new() { Size = 96, HorizontalAlignment = HorizontalAlignment.Center };

    private readonly TextBlock startHint = Styles.Text(null);

    // The two ends of the page while the conversation goes on past them. Scrolling toward an end shows more of it;
    // these are the same steps for a keyboard and a screen reader.
    private readonly Button earlier = new() { Content = MessageListViewModel.EarlierLabel, HorizontalAlignment = HorizontalAlignment.Center };

    private readonly Button newest = new() { Content = MessageListViewModel.NewestLabel, HorizontalAlignment = HorizontalAlignment.Center };

    private readonly Grid thinking = new() { ColumnSpacing = Tokens.Number("DvSpace3") };

    private readonly Facet thinkingPlate = new();

    private readonly Avatar thinkingHead = new() { Size = 48, State = AvatarState.Thinking };

    private readonly TextBlock thinkingName = Styles.Text(null, "DvTextCaption");

    private readonly LiveStrip live = new();

    private readonly ConversationDisplaySettings display =
        ((App)Application.Current).Services.GetRequiredService<ConversationDisplaySettings>();

    private readonly TextBlock day = Styles.Text(null, "DvTextCaption");

    private readonly Border dayPill = new()
    {
        HorizontalAlignment = HorizontalAlignment.Center,
        VerticalAlignment = VerticalAlignment.Top,
        Visibility = Visibility.Collapsed,
        IsHitTestVisible = false,
    };

    // The run strip has its own row below the scrollable messages.
    private readonly Grid liveEdge = new() { VerticalAlignment = VerticalAlignment.Bottom, HorizontalAlignment = HorizontalAlignment.Stretch };

    private readonly StackPanel thinkingFrom = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private ConversationStyle? thinkingStyle;

    // The older reply whose actions a press showed. A press on another hides them: one at a time.
    private ChatEntry? pinned;

    private readonly FailureLine failure = new();

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly StatusNote notice = new();

    private readonly SpokenWords spoken = new();

    // One delegate for every refresh, so a message's parameters stay equal while nothing changed in them.
    private readonly Action<Guid> focusAnswer;

    private Window? window;

    private MessageListViewModel? model;

    private ChatEntryParameters? parameters;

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
        AutomationProperties.SetAutomationId(scroller, "MessageList");
        BuildStart();
        BuildThinking();
        failure.Retry += async (_, _) => await (model?.Retry() ?? Task.CompletedTask);

        column.MaxWidth = Tokens.Number("DvMeasure");
        column.Padding = new(Tokens.Number("DvSpace4"), Tokens.Number("DvSpace5"), Tokens.Number("DvSpace4"), Tokens.Number("DvSpace4"));
        AutomationProperties.SetAutomationId(earlier, "MessageListEarlier");
        AutomationProperties.SetAutomationId(newest, "MessageListNewest");
        earlier.Click += (_, _) => ShowEarlier();
        newest.Click += (_, _) => ShowNewestFromAction();
        column.Children.Add(start);
        column.Children.Add(earlier);
        column.Children.Add(newest);
        column.Children.Add(thinking);
        column.Children.Add(failure);
        column.Children.Add(problem);
        column.Children.Add(notice);

        // The column sits at the foot of the view while it is shorter than the view, and grows upward from there.
        floor.Children.Add(column);
        scroller.Content = floor;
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

            ShowDay();
            Extend();
        };
        column.SizeChanged += (_, _) =>
        {
            KeepFoot();
            ShowDay();
        };

        liveEdge.MaxWidth = column.MaxWidth;
        liveEdge.Padding = new(Tokens.Number("DvSpace4"), 0, Tokens.Number("DvSpace4"), 0);
        live.HorizontalAlignment = HorizontalAlignment.Left;
        live.VerticalAlignment = VerticalAlignment.Bottom;
        liveEdge.Children.Add(live);
        liveEdge.Visibility = Visibility.Collapsed;

        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        SetRow(scroller, 1);
        SetRow(liveEdge, 2);
        Children.Add(scroller);
        Children.Add(liveEdge);
        dayPill.Child = day;
        dayPill.Padding = Tokens.Space("DvSpace3", "DvSpace1");
        dayPill.Margin = new(0, Tokens.Number("DvSpace2"), 0, 0);
        dayPill.CornerRadius = new(Tokens.Number("DvSpace4"));
        Children.Add(dayPill);
        Children.Add(spoken);
        this.WhenShownOrRethemed(Paint);
        Loaded += (_, _) =>
        {
            window = ((App)Application.Current).MainWindow;
            window?.Activated += WindowActivated;
            display.PropertyChanged += DisplayChanged;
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

    internal LiveStrip RunIndicator => live;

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
            }

            model = value;

            if (model is not null)
            {
                model.PropertyChanged += Changed;
                model.NewestRequested += ShowNewest;
            }

            Draw();
        }
    }

    /// <summary>How many messages are on the page now, for a bench that measures the list.</summary>
    public int Count => column.Children.OfType<ChatEntry>().Count();

    #endregion

    #region Public Methods

    /// <summary>
    /// Brings the newest message into view. For when the person sends: they want to see what they wrote,
    /// wherever they had scrolled to. Replies do not call this, so reading further up is never interrupted.
    /// </summary>
    public void ShowNewest()
    {
        atFoot = true;
        replyKey = null;
        QueueDraw();
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, ToFoot);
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
        thinkingFrom.Children.Add(thinkingName);
        thinkingName.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetAccessibilityView(thinkingName, AccessibilityView.Raw);
        thinking.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        thinking.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        LayThinking();
    }

    // The bot thinking before any of its words: its head on a plate with the words beside it where a conversation is
    // set as a document, and one small pill holding the head and the words where both sides speak in bubbles.
    private void LayThinking()
    {
        var style = ThemeTokens.Current.Surfaces.Conversation;
        if (style == thinkingStyle)
        {
            return;
        }

        thinkingStyle = style;
        var bubbles = style is ConversationStyle.Bubbles;
        thinking.Children.Clear();
        thinkingPlate.Children.Remove(thinkingHead);
        thinkingPlate.Children.Remove(thinkingFrom);
        thinkingPlate.Role = FacetRole.Control;
        thinkingHead.Size = (int)Tokens.Number(bubbles ? "DvAvatar24" : "DvAvatar48");
        thinkingHead.VerticalAlignment = VerticalAlignment.Center;
        thinkingPlate.Children.Add(thinkingHead);

        if (bubbles)
        {
            thinkingPlate.Padding = Tokens.Space("DvSpace3", "DvSpace1");
            thinkingPlate.ColumnSpacing = Tokens.Number("DvSpace2");
            thinkingPlate.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            thinkingPlate.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            thinkingFrom.Padding = new(0);
            thinkingFrom.VerticalAlignment = VerticalAlignment.Center;
            SetColumn(thinkingFrom, 1);
            thinkingPlate.Children.Add(thinkingFrom);
            thinking.Children.Add(thinkingPlate);
            return;
        }

        thinkingPlate.Padding = new(Tokens.Number("DvSpace1"));
        thinkingPlate.ColumnSpacing = 0;
        thinkingPlate.ColumnDefinitions.Clear();
        thinkingFrom.Padding = new(0, Tokens.Number("DvSpace1"), 0, 0);
        thinkingFrom.VerticalAlignment = VerticalAlignment.Top;
        SetColumn(thinkingFrom, 1);
        thinking.Children.Add(thinkingPlate);
        thinking.Children.Add(thinkingFrom);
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

    private void Changed(object? sender, System.ComponentModel.PropertyChangedEventArgs change) => QueueDraw();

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

        AutomationProperties.SetName(scroller, list.Name);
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
            start: 2,
            tail: 5);

        earlier.Visibility = Shown(list.HasEarlier);
        newest.Visibility = Shown(list.Later > 0);

        LayThinking();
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
        Paint();
        held?.Invoke();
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

    private void DisplayChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs args)
    {
        if (args.PropertyName is nameof(ConversationDisplaySettings.MessageTimes))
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

        var now = new ChatEntryParameters(list.BotName, list.BotHue)
        {
            BotId = list.BotId,
            BotPicture = list.BotPicture,
            BotSheetAddress = list.BotSheetAddress,
            BotSheet = list.BotSheet,
            Asker = list.Asker,
            TimeFormat = display.MessageTimes,
            RunAddress = list.RunAddress,
            Decide = list.Decide is null ? null : Decide,
            SendCard = list.SendCard,
            Forget = list.Forget,
            ForgottenNotes = forgotten,
            MemoryHref = list.MemoryHref,
            Takeovers = list.Takeovers,
            ReadWhole = list.ReadWhole,
            LoadUsage = list.LoadUsage,
            ShowVersion = list.OnShowVersion is null ? null : list.ShowVersion,
            Regenerate = list.OnRegenerate is null ? null : list.Regenerate,
            Edit = list.OnEdit is null ? null : list.Edit,
            Delete = list.OnDelete is null ? null : list.Delete,
            ChangeText = list.OnChangeText is null ? null : list.ChangeText,
            React = list.CanReact && list.OnReact is not null ? list.React : null,
            Answered = answered,
            FocusAnswer = focusAnswer,
            ShowMessage = ShowMoment,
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
        dayPill.Background = Tokens.Brush(this, "DvBg2");
        day.Foreground = Tokens.Brush(this, "DvText2");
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

    private static bool HasFocus(Button action) => action.FocusState is not FocusState.Unfocused;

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

    private void ShowNewestFromAction()
    {
        var focused = HasFocus(newest);
        model?.ShowNewest();

        if (focused)
        {
            scroller.Focus(FocusState.Programmatic);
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

        HashSet<string> stays = [.. shown.Select(message => message.Key)];
        var view = scroller.VerticalOffset;
        FrameworkElement? reading = HasFocus(earlier)
            ? earlier
            : column.Children.OfType<ChatEntry>().FirstOrDefault(entry =>
                entry.Tag is string name && stays.Contains(name) && Top(entry) + entry.ActualHeight > view);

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
        var first = atFoot ? null : column.Children.OfType<ChatEntry>().FirstOrDefault(entry =>
        {
            if (entry.ActualHeight <= 0 || entry.Timestamp is null)
            {
                return false;
            }

            var top = Top(entry);
            return top < bottom && top + entry.ActualHeight > offset;
        });

        dayPill.Visibility = Shown(first?.Timestamp is not null);
        if (first?.Timestamp is { } at)
        {
            var local = at.ToLocalTime();
            day.Text = local.ToString(
                local.Year == DateTime.Now.Year ? "ddd, MMM d" : "MMM d, yyyy",
                System.Globalization.CultureInfo.CurrentCulture);
        }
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

        if (replyKey is not null && column.Children.OfType<ChatEntry>().FirstOrDefault(entry => entry.Tag as string == replyKey) is { } reply)
        {
            // The page never moves back by itself. A reply whose top is already above the view, because its words came
            // after work that filled the view or the page was opened in the middle of it, is followed to its end.
            var rest = ReplyViewport.RestAt(scroller.VerticalOffset, Top(reply), scroller.ScrollableHeight, Tokens.Number("DvFocusWidth"), out var forget);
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
