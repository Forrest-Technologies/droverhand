namespace Drover.Native.Chat;

/// <summary>What a message is shown with: the bot it belongs to, and what its cards may ask of the conversation.</summary>
/// <param name="BotName">The bot whose conversation, or whose part of handed work, the message is in.</param>
/// <param name="BotHue">That bot's identity hue.</param>
public sealed record ChatEntryParameters(string BotName, int BotHue)
{
    #region Properties

    /// <summary>The bot that wrote what a person would have written here, on a bot's side of work handed to it.</summary>
    public string? Asker { get; init; }

    public Guid BotId { get; init; }

    public string? BotPicture { get; init; }

    public string? BotSheetAddress { get; init; }

    public SpriteSheetBody? BotSheet { get; init; }

    public MessageTimeFormat TimeFormat { get; init; }

    /// <summary>True inside work handed to another bot: no head beside each message, the card has it.</summary>
    public bool Compact { get; init; }

    /// <summary>Where a reply leads to the run that wrote it, as a timeline. Without it, replies lead nowhere.</summary>
    public Func<Guid, string>? RunAddress { get; init; }

    /// <summary>Sends a person's answer to a tool call that waits for one. Returns why it failed, or nothing.</summary>
    public Func<Guid, bool, Task<string?>>? Decide { get; init; }

    public Func<CardAnswer, Task<string?>>? SendCard { get; init; }

    /// <summary>Removes a note the bot saved, from its card, while it still says the given text.</summary>
    public Func<Guid, string, Task<ForgetOutcome>>? Forget { get; init; }

    /// <summary>The notes forgotten from their cards, which then say so.</summary>
    public IReadOnlySet<Guid> ForgottenNotes { get; init; } = ImmutableHashSet<Guid>.Empty;

    /// <summary>The bot's memory beside the conversation, where a note that changed since its card can be seen.</summary>
    public string? MemoryHref { get; init; }

    /// <summary>What a request for a person at the bot's screen needs here. Without it such a request is a plain tool card.</summary>
    public ScreenTakeovers? Takeovers { get; init; }

    /// <summary>Reads a text file whole, for a file card that shows only its first lines.</summary>
    public Func<SharedFile, Task<FileText>>? ReadWhole { get; init; }

    /// <summary>Reads what a finished reply's run used. Without it, the reply shows no usage.</summary>
    public Func<Guid, Task<RunUsageDetail>>? LoadUsage { get; init; }

    /// <summary>Shows another version of a place in the conversation. Without it, no message switches versions.</summary>
    public Func<Guid, Task>? ShowVersion { get; init; }

    /// <summary>Asks for another reply, by the id of the reply. Without it, no reply offers one.</summary>
    public Func<Guid, Task>? Regenerate { get; init; }

    /// <summary>Sends an edit of a person's message, by its id. Without it, no message offers an edit.</summary>
    public Func<Guid, string, Task>? Edit { get; init; }

    /// <summary>Deletes a message, by its id, with the rest of its reply. Without it, no message offers a delete.</summary>
    public Func<Guid, Task>? Delete { get; init; }

    /// <summary>Rewrites the words of a message in place, by its id. Without it, no message offers that.</summary>
    public Func<Guid, string, Task>? ChangeText { get; init; }

    /// <summary>Toggles the person's reaction with a key on a message, by the message's id. Without it, no reaction bar.</summary>
    public Func<Guid, string, Task>? React { get; init; }

    /// <summary>The calls a person answered here. Their ledger rows open to take the answer's place, and stay open.</summary>
    public IReadOnlySet<Guid> Answered { get; init; } = ImmutableHashSet<Guid>.Empty;

    /// <summary>Brings a card quoted above a person's answer into view and opens it.</summary>
    public Action<Guid>? FocusAnswer { get; init; }

    public Action<Guid>? ShowMessage { get; init; }

    public Action<ChatMessage>? Reply { get; init; }

    #endregion
}

/// <summary>
/// One message of a conversation: a person's words and files, or a bot's words and the tool calls it made with
/// them. A call that handed work to another bot is that work's card, with the other bot's own messages inside it,
/// shown by this same control. A bot speaks from its head. Where a theme sets a conversation as a document, the
/// character stands on a plate beside its words, and the plate's edge takes the live color while the bot is writing,
/// and only then. Where a theme sets it as bubbles, the head stands small before the bot's name over the first
/// bubble of its turn, and both sides speak in bubbles with no line around them. A reply's actions (its footer and
/// the way to what happened) stay in view on the newest reply. An older reply shows them while the keyboard's focus
/// is in it, or after a press on its words or its name, and is one stop for the keyboard; hovering does nothing.
/// </summary>
public sealed class ChatEntry : ContentControl
{
    #region Private Fields

    private enum Editing
    {
        None,
        Resend,
        Text,
    }

    private const double BubbleShare = 0.85;

    private readonly Border ring = new();

    private readonly Facet plate = new();

    private readonly Avatar head = new() { Size = 48 };

    private readonly TextBlock name = Styles.Text(null, "DvTextCaption");


    private readonly Link run = new() { Text = "Show activity", MinHeight = Targets.Minimum };

    private readonly MarkdownView words = new();

    private readonly UnusableToolRequestCard unusableReply = new();

    private readonly ReplyReasoning reasoning = new();

    // The turn's work as one list, on the turn's first message.
    private readonly WorkLedger ledger = new();

    private readonly WorkLedger ledgerAfter = new();

    private readonly ReplySources sources = new();

    private readonly StackPanel tools = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly StackPanel files = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Facet bubble = new();

    private readonly RuleSuggestionCard suggestion = new();

    private readonly OutreachRow outreach = new();

    private OutreachCardViewModel? outreachModel;

    private RuleSuggestionCardViewModel? suggestionModel;

    private readonly QuoteAbove quoteAbove = new();

    // A bot's words, where the theme sets both sides of a conversation in bubbles.
    private readonly Facet reply = new();

    private readonly StackPanel replyBody = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextBlock said = Styles.Text(null);

    private readonly TextBlock sentBy = Styles.Text(null, "DvTextCaption");

    // What another system sent with a routine's call: outside material, so it stands apart from the words and is
    // closed until a person opens it, and a long body is held in a bounded block.
    private readonly Disclosure received = new() { Title = ChatRows.ReceivedWithCall, Inset = "DvSpace3" };

    private readonly CodeBlock receivedBody = new() { Bounded = true, CopyLabel = ChatRows.CopyReceived };

    private readonly TextBlock pending = Styles.Text(null, "DvTextCaption");

    private readonly MessageTimeLine messageLine = new();

    private readonly PlainButton timestamp = new()
    {
        Ink = "DvText3",
        FontSize = Tokens.Number("DvText12"),
        MinWidth = Targets.Minimum,
        HoverFill = null,
        Padding = new(0),
        VerticalAlignment = VerticalAlignment.Bottom,
        RingInside = true,
    };

    private readonly Flyout timestampDetail = new();

    private readonly ReplyFooter footer = new();

    private readonly MessageVersions versions = new();

    private readonly StackPanel editor = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextArea edit = new() { Rows = 3 };

    private readonly Button sendEdit = new() { Kind = ButtonKind.Primary, Content = ChatRows.SendEditLabel };

    private readonly Button cancelEdit = new() { Kind = ButtonKind.Quiet, Content = ChatRows.CancelEditLabel };

    // The menu of what a message can be asked to do. A right-click, a long press and Shift+F10 open it too.
    private readonly Menu more = new() { TriggerIcon = IconName.More, ShowTriggerLabel = false };

    // The reactions on the message: the bar at the top of the menu, and the chips under it.
    private readonly ReactionBar reactionBar = new();

    private readonly ReactionChips reactions = new();

    private IReadOnlyList<MessageAction> menuActions = [];

    private bool menuFromPerson;

    private Editing editing;

    private ChatEntryShape? shape;

    private ChatMessage? shown;

    private ChatEntryParameters? with;

    private Guid? usageRun;

    private bool moment;

    private ConversationStyle? laidStyle;

    // Who speaks, over a bot's words: a press on it shows an older reply's actions, as a press on the words does.
    private FrameworkElement? fromRow;

    private bool newest = true;

    private bool hasFooter;

    private bool leads;

    private bool reveals;

    private bool pinned;

    private bool focusWithin;

    // A press on a link in the words and the press the list hears of it come in either order. Each is remembered for
    // the turn it came in, so the link opens and the actions stay as they were.
    private bool linkPressed;

    private bool pressToggled;

    #endregion

    #region Constructors

    public ChatEntry()
    {
        IsTabStop = false;
        UseSystemFocusVisuals = false;
        HorizontalContentAlignment = HorizontalAlignment.Stretch;
        VerticalContentAlignment = VerticalAlignment.Stretch;

        // The ring of the message a link landed on lies around the message and takes no room from it.
        var around = Tokens.Number("DvFocusWidth") + Tokens.Number("DvFocusOffset");
        ring.BorderThickness = new(Tokens.Number("DvFocusWidth"));
        ring.Padding = new(Tokens.Number("DvFocusOffset"));
        ring.Margin = new(-around);
        Content = ring;

        plate.Role = FacetRole.Control;
        plate.Padding = new(Tokens.Number("DvSpace1"));
        plate.VerticalAlignment = VerticalAlignment.Top;
        plate.Children.Add(head);

        said.IsTextSelectionEnabled = true;
        bubble.Padding = Tokens.Space("DvSpace4", "DvSpace2");
        bubble.HorizontalAlignment = HorizontalAlignment.Right;
        reply.Padding = bubble.Padding;
        reply.Children.Add(replyBody);
        sentBy.HorizontalAlignment = pending.HorizontalAlignment = HorizontalAlignment.Right;
        sentBy.TextAlignment = TextAlignment.Right;

        name.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"];
        name.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetAccessibilityView(name, AccessibilityView.Raw);
        run.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"];
        run.HorizontalAlignment = HorizontalAlignment.Right;

        var buttons = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2"), HorizontalAlignment = HorizontalAlignment.Right };
        buttons.Children.Add(cancelEdit);
        buttons.Children.Add(sendEdit);
        editor.Children.Add(edit);
        editor.Children.Add(buttons);
        editor.KeyDown += (_, args) =>
        {
            if (args.Key is Windows.System.VirtualKey.Escape)
            {
                args.Handled = true;
                StopEditing();
            }
        };
        sendEdit.Click += async (_, _) => await SendEdit();
        cancelEdit.Click += (_, _) => StopEditing();
        unusableReply.Retry += async (_, _) => await Act();

        // The focus is read once it has settled: on its way from one part of a reply to the next it is nowhere.
        GotFocus += (_, _) => ShowFocus();
        LostFocus += (_, _) => DispatcherQueue.TryEnqueue(ShowFocus);
        // Keep the press area taller than its caption without setting the line height.
        var timeInset = (Targets.Minimum - Tokens.Number("DvSpace4")) / 2;
        timestamp.Margin = new(0, -timeInset, 0, -timeInset);
        AutomationProperties.SetAutomationId(timestamp, "MessageTimestamp");
        timestamp.Click += (_, _) => timestampDetail.ShowAt(timestamp);
        timestampDetail.Placement = FlyoutPlacementMode.Top;
        Loaded += (_, _) => RefreshTimestamp();
        footer.UsageClosed += () => DispatcherQueue.TryEnqueue(ShowFocus);
        quoteAbove.Pressed += QuotePressed;
        Tapped += Pressed;
        KeyDown += KeyPressed;
        AddHandler(RightTappedEvent, new RightTappedEventHandler(RightPressed), handledEventsToo: true);
        AddHandler(HoldingEvent, new HoldingEventHandler(Held), handledEventsToo: true);
        SizeChanged += (_, _) => Fit();
        words.LinkPressed += LinkPressed;
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Public Methods

    /// <summary>
    /// Shows a message, or what changed of the one already shown: text that arrived, a call that moved on. A message
    /// of an older reply (<paramref name="isNewest"/> false) keeps its actions out of sight until asked.
    /// </summary>
    public void Show(ChatMessage message, ChatEntryParameters parameters, bool isMoment = false, bool isNewest = true)
    {
        var style = ThemeTokens.Current.Surfaces.Conversation;
        var asBefore = parameters == with && isMoment == moment && isNewest == newest && style == laidStyle;
        if (asBefore && Same(message, shown))
        {
            return;
        }

        (shown, with, moment, newest) = (message, parameters, isMoment, isNewest);
        RefreshTimestamp();
        var wanted = ChatRows.Shape(message, parameters.Compact);
        var hasOutreach = !message.FromPerson && message.Outreach is not null;

        // A theme may set a conversation another way, so what is laid out is for the shape and the style both.
        if (wanted != shape || style != laidStyle || hasOutreach != (outreachModel is not null))
        {
            (shape, laidStyle) = (wanted, style);
            ring.Child = Lay(wanted, style is ConversationStyle.Bubbles, hasOutreach);
        }

        AutomationProperties.SetName(this, ChatRows.EntryName(message, parameters.BotName, parameters.Asker));
        Describe(message, parameters);
        IsTabStop = isMoment || reveals || menuActions.Count > 0;

        // Words further on in a turn hang close under the message above; one with nothing left to show takes no room.
        Margin = shape is ChatEntryShape.Continued ? new(0, Tokens.Number("DvSpace2") - Tokens.Number("DvSpace5"), 0, 0) : new(0);
        Visibility = Shown(shape is not ChatEntryShape.Continued || HasAnyShown());
        Fit();
        Paint();
    }

    // A conversation is worked out anew each time it changes, so a message that did not change comes as a new
    // object that says the same. Its calls, files, sources, and ledgers are compared one by one; a call under way
    // differs each time.
    private static bool Same(ChatMessage message, ChatMessage? before) =>
        before is not null
        && (ReferenceEquals(message, before)
            || (message with
            {
                Tools = before.Tools,
                Files = before.Files,
                Sources = before.Sources,
                Ledger = before.Ledger,
                LedgerAfter = before.LedgerAfter,
            } == before
                && SameTools(message.Tools, before.Tools)
                && SameSequence(message.Files, before.Files)
                && SameSequence(message.Sources, before.Sources)
                && SameLedger(message.Ledger, before.Ledger)
                && SameLedger(message.LedgerAfter, before.LedgerAfter)));

    internal static bool SameLedger(IReadOnlyList<LedgerStep>? a, IReadOnlyList<LedgerStep>? b)
    {
        if (ReferenceEquals(a, b))
        {
            return true;
        }

        if (a is null || b is null || a.Count != b.Count)
        {
            return false;
        }

        for (var index = 0; index < a.Count; index++)
        {
            if (!SameStep(a[index], b[index]))
            {
                return false;
            }
        }

        return true;
    }

    internal static bool SameStep(LedgerStep a, LedgerStep b) =>
        ReferenceEquals(a, b)
        || (a.Key == b.Key
            && a.Reasoning == b.Reasoning
            && a.Thinking == b.Thinking
            && SameTools(a.Calls, b.Calls));

    private static bool SameTools(IReadOnlyList<ToolCard> a, IReadOnlyList<ToolCard> b)
    {
        if (ReferenceEquals(a, b))
        {
            return true;
        }

        if (a.Count != b.Count)
        {
            return false;
        }

        for (var index = 0; index < a.Count; index++)
        {
            if (!SameTool(a[index], b[index]))
            {
                return false;
            }
        }

        return true;
    }

    private static bool SameTool(ToolCard a, ToolCard b) =>
        ReferenceEquals(a, b)
        || (a with { Output = b.Output, Facts = b.Facts, Delegation = b.Delegation } == b
            && SameSequence(a.Output, b.Output)
            && SameSequence(a.Facts, b.Facts)
            && SameDelegation(a.Delegation, b.Delegation));

    private static bool SameDelegation(DelegationItem? a, DelegationItem? b)
    {
        if (ReferenceEquals(a, b))
        {
            return true;
        }

        if (a is null || b is null || a with { Work = b.Work } != b || a.Work.Count != b.Work.Count)
        {
            return false;
        }

        for (var index = 0; index < a.Work.Count; index++)
        {
            if (!Same(a.Work[index], b.Work[index]))
            {
                return false;
            }
        }

        return true;
    }

    private static bool SameSequence<T>(IReadOnlyList<T> a, IReadOnlyList<T> b) =>
        ReferenceEquals(a, b) || (a.Count == b.Count && a.SequenceEqual(b));

    internal DateTimeOffset? Timestamp => shown?.At;

    internal void RefreshTimestamps()
    {
        RefreshTimestamp();
        foreach (var card in tools.Children.OfType<DelegationCard>())
        {
            if (card.ChildContent is StackPanel child)
            {
                foreach (var entry in child.Children.OfType<ChatEntry>())
                {
                    entry.RefreshTimestamps();
                }
            }
        }
    }

    private void RefreshTimestamp()
    {
        var at = shown?.At;
        timestamp.Visibility = Shown(at is not null);
        if (at is not { } sent)
        {
            return;
        }

        var zone = TimeZoneInfo.Local;
        var format = with?.TimeFormat ?? MessageTimeFormat.TwelveHour;
        var label = MessageTimes.Label(sent, DateTimeOffset.UtcNow, zone, format);
        var full = MessageTimes.Full(sent, zone, format);
        if (timestamp.Content is string shownLabel && shownLabel == label && timestamp.Tag is string exact
            && exact == full)
        {
            return;
        }

        timestamp.Tag = full;
        timestamp.Content = label;
        ToolTipService.SetToolTip(timestamp, full);
        AutomationProperties.SetName(timestamp, full);
        var detail = Styles.Text(full);
        detail.TextWrapping = TextWrapping.Wrap;
        detail.MaxWidth = Tokens.Number("DvTooltipWidth");
        timestampDetail.Content = detail;
    }

    private bool HasAnyShown()
    {
        // Only words further on in a bot's turn ask this. A suggested rule stands only under a person's words, and its
        // card keeps itself visible while empty, so it is not counted here.
        UIElement[] parts = [words, unusableReply, sources, tools, files, reactions, outreach];
        return hasFooter || parts.Any(part => part.Visibility is Visibility.Visible);
    }

    /// <summary>Puts the focus on the message a link named, so a keyboard or a screen reader lands there too.</summary>
    public void Land() => Focus(FocusState.Programmatic);

    internal bool FocusAnsweredCall(Guid callId, Action<FrameworkElement>? showCard = null)
    {
        if (Visibility is not Visibility.Visible)
        {
            return false;
        }

        if (ledger.FocusCall(callId) || ledgerAfter.FocusCall(callId))
        {
            return true;
        }

        var card = tools.Children.OfType<CardCall>()
            .FirstOrDefault(entry => entry.CallId == callId);
        if (card is null)
        {
            return false;
        }

        card.TakeFocus();
        showCard?.Invoke(card);
        return true;
    }

    /// <summary>Raised when a press showed this older reply's actions: the list then hides another's.</summary>
    public event Action<ChatEntry>? Pinned;

    /// <summary>Hides the actions a press showed, for when a press shows another reply's.</summary>
    public void Unpin() => Pin(false);

    /// <summary>True for an older reply that keeps actions out of sight until asked: it opens and closes.</summary>
    internal bool Reveals => reveals;

    /// <summary>True while an older reply's actions are in view.</summary>
    internal bool ActionsShown => footer.Visibility is Visibility.Visible || run.Visibility is Visibility.Visible;

    /// <summary>Shows or hides an older reply's actions, as a press does, for assistive technology.</summary>
    internal void ShowActions(bool value)
    {
        if (reveals)
        {
            Pin(value);
        }
    }

    #endregion

    #region Laying Out

    protected override AutomationPeer OnCreateAutomationPeer() => new ChatEntryPeer(this);

    private FrameworkElement Lay(ChatEntryShape wanted, bool bubbles, bool hasOutreach)
    {
        Detach(words, unusableReply, reasoning, ledger, ledgerAfter, sources, tools, files, reactions, footer, versions, editor, quoteAbove);
        Detach(bubble, suggestion, outreach, reply, sentBy, received, pending, plate, head, name, run, timestamp, messageLine, said);
        fromRow = null;
        words.HorizontalAlignment = HorizontalAlignment.Stretch;

        var layout = wanted switch
        {
            ChatEntryShape.Person => (FrameworkElement)PersonColumn(),
            ChatEntryShape.Tools => Column(HorizontalAlignment.Stretch, tools, sources, files, reactions, timestamp, versions),
            ChatEntryShape.Compact => Column(
                HorizontalAlignment.Stretch, reasoning, ledger, quoteAbove, WithTime(words), editor, unusableReply,
                ledgerAfter, sources, tools, files, reactions),
            ChatEntryShape.Continued => Continued(bubbles || hasOutreach),
            _ => bubbles ? SpokenInBubbles() : Spoken(hasOutreach),
        };
        timestamp.HorizontalAlignment = HorizontalAlignment.Right;
        return layout;
    }

    private StackPanel PersonColumn()
    {
        versions.HoldMore(more);
        bubble.Children.Add(WithTime(said));
        var answer = Column(HorizontalAlignment.Right, quoteAbove, bubble, suggestion, editor);
        suggestion.HorizontalAlignment = HorizontalAlignment.Stretch;
        answer.Spacing = 0;
        return Column(HorizontalAlignment.Right, answer, reactions, sentBy, received, files, pending, versions);
    }

    // Words further on in a turn hang under its head, in line with its words: the work done since the words before,
    // the words, the work after them at the turn's end, what they cite, the calls that stay cards, and the footer where
    // the reply ends.
    private StackPanel Continued(bool inBubble)
    {
        footer.Hold(versions);
        footer.HoldMore(more);
        var column = Column(HorizontalAlignment.Stretch, ledger, quoteAbove, inBubble ? InBubble() : WithTime(words), reactions,
            editor, unusableReply, ledgerAfter, sources, tools, files, footer);
        reply.HorizontalAlignment = HorizontalAlignment.Left;
        return column;
    }

    // Who speaks, on one line: the bot's head where the theme sets it there, its name, and, at the line's end, the way
    // to what happened. What the bot is doing is said at the live edge of the conversation.
    private Grid From(bool withHead)
    {
        // A surface no one sees, so a press between the name and the link is a press on this line.
        var from = new Grid
        {
            ColumnSpacing = Tokens.Number("DvSpace2"),
            Background = new SolidColorBrush(Microsoft.UI.Colors.Transparent),
        };
        FrameworkElement[] parts = withHead ? [head, name, run] : [name, run];
        foreach (var part in parts)
        {
            var width = ReferenceEquals(part, run) ? new GridLength(1, GridUnitType.Star) : GridLength.Auto;
            from.ColumnDefinitions.Add(new() { Width = width });
            Grid.SetColumn(part, from.Children.Count);
            from.Children.Add(part);
        }

        fromRow = from;
        return from;
    }

    // A bot's words in a surface of their own, as wide as they need and no wider than a person's.
    private Facet InBubble()
    {
        replyBody.Children.Add(WithTime(words));
        replyBody.Children.Add(outreach);
        return reply;
    }

    private MessageTimeLine WithTime(FrameworkElement text)
    {
        messageLine.Children.Add(text);
        messageLine.Children.Add(timestamp);
        return messageLine;
    }

    // A bot's words where both sides speak in bubbles: its head, small, before its name over the turn's first bubble,
    // then what it reasoned or the work before its words, the words in their bubble, the work after them, and under it
    // at the full width the sources, the calls that stay cards, the files, and the footer.
    private StackPanel SpokenInBubbles()
    {
        head.Size = (int)Tokens.Number("DvAvatar24");
        head.VerticalAlignment = VerticalAlignment.Center;
        footer.Hold(versions);
        footer.HoldMore(more);
        var from = From(withHead: true);
        var side = HorizontalAlignment.Stretch;
        var body = Column(side, from, reasoning, ledger, quoteAbove, InBubble(), reactions, editor, unusableReply,
            ledgerAfter, sources, tools, files, footer);
        reply.HorizontalAlignment = HorizontalAlignment.Left;
        return body;
    }

    // A bot's words beside its head: the plate, then who speaks, what it reasoned or, for a turn, its work as one list,
    // the words and the sources they cite, the calls that stay cards, and what the reply used.
    private Grid Spoken(bool hasOutreach)
    {
        head.Size = (int)Tokens.Number("DvAvatar48");
        plate.Children.Add(head);
        var from = From(withHead: false);

        // A reply's versions and the way to another reply stand on its footer's one line, after copy.
        footer.Hold(versions);
        footer.HoldMore(more);
        var body = Column(HorizontalAlignment.Stretch, from, reasoning, ledger, quoteAbove,
            hasOutreach ? InBubble() : WithTime(words), reactions, editor, unusableReply, ledgerAfter, sources, tools,
            files, footer);
        reply.HorizontalAlignment = HorizontalAlignment.Left;
        body.Padding = new(0, Tokens.Number("DvSpace1"), 0, 0);

        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace3") };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        Grid.SetColumn(body, 1);
        row.Children.Add(plate);
        row.Children.Add(body);
        return row;
    }

    private static StackPanel Column(HorizontalAlignment side, params FrameworkElement[] parts)
    {
        var column = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        foreach (var part in parts)
        {
            part.HorizontalAlignment = side;
            column.Children.Add(part);
        }

        return column;
    }

    private static void Detach(params FrameworkElement[] parts)
    {
        foreach (var part in parts)
        {
            (part.Parent as Panel)?.Children.Remove(part);
        }
    }

    // A person's words and files keep to their side and never run the full width. Tool calls made without words
    // stand in line with the bot's words; a phone gives them the full width, and so does handed work, where the
    // bot's head stands beside the card.
    private void Fit()
    {
        if (ActualWidth <= 0 || with is null)
        {
            return;
        }

        var most = Math.Floor(ActualWidth * BubbleShare);
        if (bubble.MaxWidth != most)
        {
            quoteAbove.MaxWidth = bubble.MaxWidth = sentBy.MaxWidth = received.MaxWidth = reply.MaxWidth = most;
        }

        if (reactions.MaxWidth != most)
        {
            reactions.MaxWidth = most;
        }

        // Where both sides speak in bubbles no plate stands beside the words, so nothing is set in to clear one.
        var wide = XamlRoot is { } root && root.Size.Width >= (double)Styles.Dictionary["DvBreakPhone"];
        var under = laidStyle is ConversationStyle.Bubbles
            ? 0
            : Tokens.Number("DvAvatar48") + (2 * Tokens.Number("DvSpace1")) + (2 * Tokens.Number("DvBorder"))
                + Tokens.Number("DvSpace3");
        var isHandoffNote = shown?.Tools.Any(tool => tool.Delegation is { IsNote: true }) is true;
        var inset = shape is ChatEntryShape.Tools && !with.Compact && !isHandoffNote && wide ? under : 0;

        // Words further on in a turn line up with the turn's words, beside where its head stands.
        if (shape is ChatEntryShape.Continued && ring.Child is FrameworkElement laid)
        {
            laid.Margin = new(wide ? under : 0, 0, 0, 0);
        }

        var most2 = shape is ChatEntryShape.Person ? most : double.PositiveInfinity;

        if (tools.Margin.Left != inset)
        {
            tools.Margin = new(inset, 0, 0, 0);
            files.Margin = sources.Margin = shape is ChatEntryShape.Tools ? new(inset, 0, 0, 0) : new(0);
        }

        if (files.MaxWidth != most2)
        {
            files.MaxWidth = most2;
        }
    }

    #endregion

    #region Showing

    private void Describe(ChatMessage message, ChatEntryParameters parameters)
    {
        said.Text = message.Text;
        quoteAbove.Show(message.Quote, parameters.BotName, alignRight: message.FromPerson);
        editing = editing switch
        {
            Editing.Resend when message.MayResend || message.MayEdit => Editing.Resend,
            Editing.Text when message.MayChangeText => Editing.Text,
            _ => Editing.None,
        };
        said.Visibility = Shown(message.Text.Length > 0 && editing is Editing.None);
        bubble.Visibility = Shown(message.FromPerson && (said.Visibility is Visibility.Visible || message.At is not null));
        editor.Visibility = Shown(editing is not Editing.None);
        edit.Label = editing is Editing.Text ? ChatRows.EditTextFieldName(message, parameters.BotName) : ChatRows.EditFieldName(parameters.BotName);
        edit.Hint = editing is Editing.Text ? ChatRows.EditTextHint(message, parameters.BotName) : ChatRows.EditHint(parameters.BotName);
        sendEdit.Content = editing is Editing.Text ? ChatRows.SaveTextLabel : ChatRows.SendEditLabel;
        sentBy.Text = message.SentBy ?? string.Empty;
        sentBy.Visibility = Shown(message.SentBy is not null);
        received.Visibility = Shown(message.ReceivedWithCall is not null || message.ReceivedFromMail is not null);
        received.Title = message.ReceivedFromMail is not null ? ChatRows.ReceivedFromMail : ChatRows.ReceivedWithCall;
        received.Body ??= receivedBody;
        receivedBody.Code = (message.ReceivedFromMail ?? message.ReceivedWithCall) is { Length: > 0 } receivedText
            ? receivedText
            : ChatRows.NothingReceived;
        pending.Text = ChatRows.Pending(parameters.BotName);
        pending.Visibility = Shown(message.Pending);

        head.BotName = parameters.BotName;
        head.Hue = parameters.BotHue;
        head.ImageUrl = parameters.BotPicture;
        head.State = BotLookState.Of(message);
        name.Text = parameters.BotName;
        run.Address = parameters.RunAddress is { } address && message.ActivityRunId is { } activityRunId ? address(activityRunId) : null;
        leads = run.Address is not null && shape is ChatEntryShape.Bot;

        var unusable = !message.FromPerson && message.UnusableToolRequest;

        if (!message.FromPerson && message.Text.Length > 0 && !unusable)
        {
            words.Streaming = message.Streaming;
            words.Text = message.Text;
        }

        words.Visibility = Shown(message.Text.Length > 0 && !unusable
            && !(editing is Editing.Text && !message.FromPerson));
        var showsWords = words.Visibility is Visibility.Visible || ChatRows.TimeStandsAlone(message, shape);
        reply.Visibility = Shown(showsWords || (!message.FromPerson && message.Outreach is not null));
        messageLine.Visibility = message.FromPerson ? bubble.Visibility : Shown(showsWords);
        unusableReply.Visibility = Shown(unusable);
        if (unusable)
        {
            unusableReply.MessageKey = message.Key;
            unusableReply.BotName = parameters.BotName;
            unusableReply.OriginalResponse = message.Text;
            unusableReply.CanRetry = ChatRows.OffersUnusableRetry(message, parameters.Regenerate is not null);
        }
        // In a turn, the reasoning and the calls that fold are rows of the work between the bot's words.
        var inTurn = message.Ledger is not null || message.LedgerAfter is not null || message.ContinuesTurn;
        reasoning.Visibility = Shown(message.Reasoning is not null && !inTurn);
        ShowWork(ledger, message.Ledger, parameters);
        ShowWork(ledgerAfter, message.LedgerAfter, parameters);

        if (message.Reasoning is { } reasoned && !inTurn)
        {
            reasoning.Show(reasoned, message.Thinking);
        }

        sources.Sources = message.Sources;
        sources.Visibility = Shown(message.Sources.Count > 0);

        var cards = message.Tools.Where(tool => !inTurn || !TurnLedger.Folds(tool)).ToList();
        Keyed.Sync(tools, cards, tool => $"{tool.Id}:{ChatRows.Shape(tool, parameters.Takeovers)}", tool => Card(tool, parameters), (card, tool) => Tell(card, tool, parameters));
        tools.Visibility = Shown(cards.Count > 0);
        Keyed.Sync(files, message.Files, file => file.Id.ToString(), _ => new FileCard(), (card, file) =>
        {
            card.File = file;
            card.ReadWhole = parameters.ReadWhole;
            card.HorizontalAlignment = message.FromPerson ? HorizontalAlignment.Right : HorizontalAlignment.Left;
        });
        files.Visibility = Shown(message.Files.Count > 0);

        ShowUsage(message, parameters);
        ShowMenu(message, parameters);
        ShowReactions(message, parameters);
        ShowVersions(message, parameters);
        ShowFooter(message, parameters);

        ShowSuggestion(message.FromPerson && message.Owned ? message.Suggestion : null);
        ShowOutreach(message.FromPerson ? null : message.Outreach);
        var reactionKeys = ChatRows.ReactionKeys(message);
        reveals = ChatRows.RevealsActions(message, newest, hasFooter, leads);
        pinned = pinned && reveals;
        IsTabStop = moment || reveals || menuActions.Count > 0 || reactionKeys.Count > 0;
        ShowActions();
    }

    private void ShowOutreach(OutreachCardViewModel? card)
    {
        if (ReferenceEquals(outreachModel, card))
        {
            return;
        }

        outreachModel = card;
        outreach.Show(card);
    }


    private void ShowSuggestion(RuleSuggestionCardViewModel? card)
    {
        if (ReferenceEquals(suggestionModel, card))
        {
            return;
        }

        suggestionModel = card;
        suggestion.Show(card);
    }

    // What the message can be asked to do: its menu. The button stands in the line under the message where it shows
    // one, and a right-click, a long press or Shift+F10 opens the same menu on any message.
    private void ShowMenu(ChatMessage message, ChatEntryParameters parameters)
    {
        var actions = ChatRows.MessageActions(
            message,
            parameters.Edit is not null,
            parameters.Regenerate is not null,
            parameters.Delete is not null,
            parameters.ChangeText is not null,
            parameters.Reply is not null,
            editing is not Editing.None);

        // Work handed to another bot is read-only here: its messages belong to another conversation.
        if (parameters.Compact)
        {
            actions = [];
        }

        if (!actions.SequenceEqual(menuActions) || message.FromPerson != menuFromPerson)
        {
            (menuActions, menuFromPerson) = (actions, message.FromPerson);
            more.Items.Clear();

            foreach (var action in actions)
            {
                var item = MenuItem.Marked(ActionMark(action), ChatRows.ActionLabel(action, message), action is MessageAction.Delete);
                item.Selected += async (_, _) => await Choose(action);
                more.Items.Add(item);
            }
        }

        more.Label = ChatRows.MoreName(message, parameters.BotName);

        // A reply's actions can fill a footer of their own, even between other messages in the same bot turn.
        var inRow = message.FromPerson || shape is not (ChatEntryShape.Compact or ChatEntryShape.Tools)
            && (message.Text.Length > 0 && actions.Contains(MessageAction.Reply)
                || ChatRows.FooterParts(message, parameters.Regenerate is not null,
                    parameters.ShowVersion is not null, parameters.LoadUsage is not null).Count > 0);
        more.Visibility = Shown(inRow && ChatRows.ShowsMoreButton(message, actions));
    }

    // The bar sits at the top of the menu, and the chips under the message. A message that does not take reactions
    // has neither: one still arriving, waiting to be sent, kept from the bot, or not stored yet.
    private void ShowReactions(ChatMessage message, ChatEntryParameters parameters)
    {
        var takes = ChatRows.ReactionKeys(message).Count > 0;
        Func<string, Task>? react = takes && parameters.React is not null
            ? key => ChooseReaction(message, key)
            : null;
        reactions.Show(message, react);
        more.Header = react is null ? null : reactionBar;

        if (react is not null)
        {
            reactionBar.Show(message, react);
        }
    }

    private async Task ChooseReaction(ChatMessage message, string key)
    {
        if (!Guid.TryParse(message.Key, out var id))
        {
            return;
        }

        more.Close();

        if (with?.React is { } react)
        {
            await react(id, key);
        }
    }

    private async Task Choose(MessageAction action)
    {
        if (shown is not { } message || with is not { } parameters || !Guid.TryParse(message.Key, out var id))
        {
            return;
        }

        switch (action)
        {
            case MessageAction.Reply:
                parameters.Reply?.Invoke(message);
                break;
            case MessageAction.Copy:
                Clipboards.Write<ChatEntry>(message.Text);
                break;
            case MessageAction.EditText:
                Edit(Editing.Text);
                break;
            case MessageAction.EditResend:
                Edit(Editing.Resend);
                break;
            case MessageAction.AnotherReply:
                await (parameters.Regenerate?.Invoke(id) ?? Task.CompletedTask);
                break;
            default:
                await (parameters.Delete?.Invoke(id) ?? Task.CompletedTask);
                break;
        }
    }

    // A right-click, and a long press that arrives as one, open the menu where it landed. Text a person is selecting
    // keeps the platform's own menu.
    private void RightPressed(object sender, RightTappedRoutedEventArgs press)
    {
        if ((press.Handled && !OnWords(press.OriginalSource as DependencyObject))
            || HasSelection(press.OriginalSource) || !OpenMenu(press.GetPosition(this)))
        {
            return;
        }

        press.Handled = true;
        KeepTextMenuShut(press.OriginalSource);
    }

    // Uno asks for a context menu after every right-tap, handled or not, and selectable text answers with its own menu
    // of text commands over this one, which can take the keys meant for it. For the press that opened this menu, the
    // text's menu stays shut.
    private void KeepTextMenuShut(object pressed)
    {
        if (pressed is not TextBlock text)
        {
            return;
        }

        text.ContextMenuOpening += ShutTextMenu;
        DispatcherQueue.TryEnqueue(() => text.ContextMenuOpening -= ShutTextMenu);
    }

    private static void ShutTextMenu(object sender, ContextMenuEventArgs menu) => menu.Handled = true;

    private void Held(object sender, HoldingRoutedEventArgs press)
    {
        if (press.HoldingState is not Microsoft.UI.Input.HoldingState.Started
            || (press.Handled && !OnWords(press.OriginalSource as DependencyObject))
            || HasSelection(press.OriginalSource) || !OpenMenu(press.GetPosition(this)))
        {
            return;
        }

        press.Handled = true;
    }

    private static IconName ActionMark(MessageAction action) => action switch
    {
        MessageAction.Reply => IconName.Conversation,
        MessageAction.Copy => IconName.Copy,
        MessageAction.EditText or MessageAction.EditResend => IconName.Edit,
        MessageAction.AnotherReply => IconName.Regenerate,
        _ => IconName.Remove,
    };

    private bool OpenMenu(Windows.Foundation.Point? place)
    {
        if ((shown is not { } message || !ChatRows.OpensMenu(message, menuActions)) || (editing is not Editing.None))
        {
            return false;
        }

        more.OpenAtPoint(this, place);
        return true;
    }

    // The footer is for a finished reply: copy, the usage of the reply, another reply, and its versions.
    private void ShowFooter(ChatMessage message, ChatEntryParameters parameters)
    {
        hasFooter = false;
        if (shape is ChatEntryShape.Person or ChatEntryShape.Tools or ChatEntryShape.Compact)
        {
            return;
        }

        // While the bot writes, nothing stands under its words.
        footer.OnRegenerate = parameters.Regenerate is not null ? Act : null;
        var parts = ChatRows.FooterParts(
            message,
            parameters.Regenerate is not null,
            parameters.ShowVersion is not null,
            parameters.LoadUsage is not null);
        footer.Show(message.Text, parts, ChatRows.StoredId(message));
        hasFooter = !message.Streaming && footer.HasAny;
    }

    // The newest reply keeps its actions in view. An older one shows them while asked: the keyboard's focus is in it,
    // a press showed them, or the popover of what it used is open. Actions that go while the focus is on one of them
    // leave the focus on the reply, not on a control that is no longer there.
    private void ShowActions()
    {
        var asked = ChatRows.ShowsActions(newest, focusWithin || pinned || footer.UsageOpen);
        var before = ActionsShown;
        var (footerShown, runShown) = (hasFooter && asked, leads && asked);

        if ((!footerShown && Focused(footer) is not null) || (!runShown && Focused(run) is not null))
        {
            var state = (Focused(footer) ?? Focused(run))!.FocusState;
            Focus(state is FocusState.Pointer ? FocusState.Pointer : FocusState.Programmatic);
        }

        footer.Visibility = Shown(footerShown);
        run.Visibility = Shown(runShown);

        if (reveals && before != ActionsShown && FrameworkElementAutomationPeer.FromElement(this) is ChatEntryPeer peer)
        {
            peer.Changed(before);
        }
    }

    // What has the focus, when it is the given part of the reply or inside it.
    private UIElement? Focused(FrameworkElement part)
    {
        if (XamlRoot is not { } root || FocusManager.GetFocusedElement(root) is not UIElement focused)
        {
            return null;
        }

        DependencyObject? at = focused;
        while (at is not null && !ReferenceEquals(at, this))
        {
            if (ReferenceEquals(at, part))
            {
                return focused;
            }

            at = VisualTreeHelper.GetParent(at);
        }

        return null;
    }

    private void ShowVersions(ChatMessage message, ChatEntryParameters parameters)
    {
        versions.ShowVersion = parameters.ShowVersion;
        versions.OffersReplyAction = shape is not (ChatEntryShape.Bot or ChatEntryShape.Continued);
        versions.OnAct = (message.FromPerson ? parameters.Edit is not null : parameters.Regenerate is not null) ? () => Act() : null;
        versions.Show(message);
        versions.Visibility = Shown(versions.HasAny && editing is Editing.None);
    }

    // A person's message opens its edit in place of its words; a reply asks for another at once.
    private async Task Act()
    {
        if (shown is not { } message || with is not { } parameters || !Guid.TryParse(message.Key, out var id))
        {
            return;
        }

        if (!message.FromPerson)
        {
            await (parameters.Regenerate?.Invoke(id) ?? Task.CompletedTask);
            return;
        }

        Edit(Editing.Resend);
    }

    private void Edit(Editing kind)
    {
        if (shown is not { } message || with is not { } parameters)
        {
            return;
        }

        editing = kind;
        edit.Value = message.Text;
        Describe(message, parameters);
        Pieces.FocusWhenShown(edit, edit.TakeFocus);
    }

    private async Task SendEdit()
    {
        if (shown is not { } message || !Guid.TryParse(message.Key, out var id) || string.IsNullOrWhiteSpace(edit.Value))
        {
            return;
        }

        var kind = editing;
        var send = kind is Editing.Text ? with?.ChangeText : with?.Edit;

        if (send is null)
        {
            return;
        }

        editing = Editing.None;
        Describe(message, with!);
        await send(id, edit.Value);
    }

    private void StopEditing()
    {
        if (shown is not { } message || with is null)
        {
            return;
        }

        editing = Editing.None;
        Describe(message, with);
        Pieces.FocusWhenShown(more.IsLoaded ? more : versions, more.IsLoaded ? more.ReturnFocusToTrigger : versions.TakeFocus);
    }

    // One view model for a run, kept while the reply is of that run: its words arrive again with the model that wrote
    // them, and what was read must not be lost with the first of them.
    private void ShowUsage(ChatMessage message, ChatEntryParameters parameters)
    {
        var offered = ChatRows.OffersUsage(message, parameters.LoadUsage is not null) ? message.RunId : null;

        if (offered != usageRun)
        {
            usageRun = offered;
            footer.Model = offered is { } runId
                ? new(runId, parameters.LoadUsage!, Log.For<ReplyFooter>(), message.Model)
                : null;
        }

        footer.Model?.Model = message.Model;
    }

    private static FrameworkElement Card(ToolCard tool, ChatEntryParameters parameters) => ChatRows.Shape(tool, parameters.Takeovers) switch
    {
        ToolCardShape.Delegation => new DelegationCard(),
        ToolCardShape.Takeover => new TakeoverCall(),
        ToolCardShape.SecretInput => new SecretInputCall(),
        ToolCardShape.Card => new CardCall(tool),
        _ => new ToolCallCard(),
    };

    private static void Tell(FrameworkElement card, ToolCard tool, ChatEntryParameters parameters)
    {
        switch (card)
        {
            case DelegationCard handed when tool.Delegation is { } work:
                handed.Item = work;
                handed.ChildContent = work.Work.Count > 0 ? WorkOf(handed.ChildContent as StackPanel, work, parameters) : null;
                break;
            case TakeoverCall call when tool.Takeover is { } takeover && parameters.Takeovers is { } takeovers:
                call.Takeover = takeover;
                call.BotName = parameters.BotName;
                call.Takeovers = takeovers;
                break;
            case SecretInputCall call when tool.SecretInput is { } secret && parameters.Takeovers is { } takeovers:
                call.Secret = secret;
                call.BotName = parameters.BotName;
                call.BotId = parameters.BotId;
                call.Takeovers = takeovers;
                break;
            case CardCall cardCall:
                cardCall.Send = parameters.SendCard;
                cardCall.Show(tool, parameters.BotName);
                break;
            case ToolCallCard plain:
                plain.Card = tool;
                plain.BotName = parameters.BotName;
                plain.Decide = parameters.Decide;
                plain.Forget = parameters.Forget;
                plain.Forgotten = tool.NoteId is { } noteId && parameters.ForgottenNotes.Contains(noteId);
                plain.MemoryHref = parameters.MemoryHref;
                break;
        }
    }

    private void QuotePressed(QuoteView quote)
    {
        if (quote.CardCallId is { } callId)
        {
            with?.FocusAnswer?.Invoke(callId);
        }
        else if (Guid.TryParse(quote.MessageKey, out var source))
        {
            with?.ShowMessage?.Invoke(source);
        }
    }

    // The other bot's own messages, inside the card of the work handed to it. A waiting call there is asked for by
    // the bot that made it, and that bot works on its own screen.
    private static StackPanel WorkOf(StackPanel? kept, DelegationItem work, ChatEntryParameters parameters)
    {
        var column = kept ?? new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        var beneath = new ChatEntryParameters(work.ChildName, BotIdentity.Hue(work.ChildId))
        {
            BotId = work.ChildId,
            BotPicture = work.ChildPicture,
            BotSheetAddress = work.ChildSheetAddress,
            BotSheet = work.ChildSheet,
            Compact = true,
            TimeFormat = parameters.TimeFormat,
            Decide = parameters.Decide,
            ReadWhole = parameters.ReadWhole,
            Takeovers = ChatRows.ForBotBeneath(parameters.Takeovers, work),
        };

        Keyed.Sync(column, work.Work, entry => entry.Key, _ => new ChatEntry(), (entry, message) => entry.Show(message, beneath));
        return column;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private static void ShowWork(WorkLedger ledger, IReadOnlyList<LedgerStep>? work, ChatEntryParameters parameters)
    {
        ledger.Visibility = Shown(work is not null);
        if (work is not null)
        {
            ledger.Parameters = parameters;
            ledger.Show(work);
        }
    }

    private void Paint()
    {
        var clear = new SolidColorBrush(Microsoft.UI.Colors.Transparent);
        var bubbles = ThemeTokens.Current.Surfaces.Conversation is ConversationStyle.Bubbles;
        var ringed = (moment || reveals) && FocusState is not FocusState.Unfocused;
        ring.BorderBrush = ringed ? Tokens.Brush(this, Tokens.Focus) : clear;
        plate.Edge = shown?.Streaming is true ? Tokens.Brush(this, "DvIon") : null;

        // A bubble where both sides speak in bubbles has no line around it: its edge is its own surface.
        var hasPersonText = said.Visibility is Visibility.Visible;
        bubble.Fill = hasPersonText ? Tokens.Brush(this, "DvBubble") : clear;
        bubble.Edge = bubbles || !hasPersonText ? bubble.Fill : null;
        reply.Fill = reply.Edge = words.Visibility is Visibility.Visible || outreachModel is not null
            ? Tokens.Brush(this, "DvBg2")
            : clear;
        name.Foreground = Tokens.Brush(this, "DvText3");
    }

    #endregion

    #region Showing An Older Reply's Actions

    // The keyboard's focus in an older reply shows its actions, which are then the next stops. A press that moved the
    // focus does not count: a press shows and hides them itself.
    private void ShowFocus()
    {
        focusWithin = HoldsKeyboardFocus();
        ShowActions();
        Paint();
    }

    private bool HoldsKeyboardFocus()
    {
        if (XamlRoot is not { } root
            || FocusManager.GetFocusedElement(root) is not UIElement focused
            || focused.FocusState is FocusState.Unfocused or FocusState.Pointer)
        {
            return false;
        }

        for (DependencyObject? at = focused; at is not null; at = VisualTreeHelper.GetParent(at))
        {
            if (ReferenceEquals(at, this))
            {
                return true;
            }
        }

        return false;
    }

    // A press on an older reply's words or on its name shows its actions, and a second press hides them. A press on a
    // button, a field or a card is that control's own, a press that ends a selection of the words selects, and a
    // press on a link in the words opens the link.
    private void Pressed(object sender, TappedRoutedEventArgs press)
    {
        var source = press.OriginalSource;
        if (!reveals || linkPressed || !OnWords(source as DependencyObject) || HasSelection(source))
        {
            return;
        }

        Pin(!pinned);
        pressToggled = true;
        DispatcherQueue.TryEnqueue(() => pressToggled = false);
    }

    private void LinkPressed()
    {
        if (pressToggled)
        {
            pressToggled = false;
            Pin(!pinned);
        }

        linkPressed = true;
        DispatcherQueue.TryEnqueue(() => linkPressed = false);
    }

    // Enter or Space on the reply itself does what a press does, so its actions stay once the focus moves on.
    private void KeyPressed(object sender, KeyRoutedEventArgs key)
    {
        var contextKey = key.Key is VirtualKey.Application
            || (key.Key is VirtualKey.F10 && Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Shift).HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down));

        if (contextKey && ReferenceEquals(key.OriginalSource, this) && OpenMenu(null))
        {
            key.Handled = true;
            return;
        }

        if (reveals && ReferenceEquals(key.OriginalSource, this) && key.Key is VirtualKey.Enter or VirtualKey.Space)
        {
            key.Handled = true;
            Pin(!pinned);
        }
    }

    private bool OnWords(DependencyObject? pressed)
    {
        for (var at = pressed; at is not null && !ReferenceEquals(at, this); at = VisualTreeHelper.GetParent(at))
        {
            if (at is Microsoft.UI.Xaml.Controls.Primitives.ButtonBase or TextBox or ChatEntry or Disclosure)
            {
                return false;
            }

            if (ReferenceEquals(at, words) || ReferenceEquals(at, reply) || ReferenceEquals(at, unusableReply) || ReferenceEquals(at, fromRow))
            {
                return true;
            }
        }

        return false;
    }

    private static bool HasSelection(object pressed) => pressed is TextBlock { SelectedText.Length: > 0 };

    private void Pin(bool value)
    {
        if (pinned == value)
        {
            return;
        }

        pinned = value;
        ShowActions();

        if (value)
        {
            Pinned?.Invoke(this);
        }
    }

    #endregion
}
