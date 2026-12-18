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

    public bool ShowReplyMetrics { get; init; }

    public ConversationStyle? Style { get; init; }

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

    /// <summary>Reads a recent screenshot only when the person opens it.</summary>
    public Func<Guid, CancellationToken, Task<byte[]>>? ReadScreen { get; init; }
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

    /// <summary>Forks the conversation at a message, by its id, into a side chat. Without it, no message offers that.</summary>
    public Func<Guid, Task>? Fork { get; init; }

    public Func<Guid, Guid, Task>? Steer { get; init; }

    public Guid? ActiveRunId { get; init; }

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
/// character stands on a plate beside its words or above them in a narrow pane. Its edge is live while the bot is writing,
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

    private const double BubbleShare = 0.9;

    private readonly Border ring = new();

    private readonly MessageTimeLine messageLine = new();

    private readonly MessageTimeLine messageTail = new();

    private readonly FlowPanel actionsAndTime = new()
    {
        Gap = 0,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly TextBlock timeLabel = new() { TextWrapping = TextWrapping.Wrap, TextAlignment = TextAlignment.Right };

    private readonly PlainButton timestamp = new()
    {
        Ink = "DvText2",
        FontSize = Tokens.Number("DvText12"),
        MinWidth = Targets.Minimum,
        HoverFill = null,
        Padding = new(0),
        VerticalAlignment = VerticalAlignment.Center,
        RingInside = true,
    };

    // Role-specific and optional controls are materialized on first use so an ordinary message creates only the
    // elements it actually displays.
    private Facet? plate;

    private Avatar? head;

    private TextBlock? name;

    private Link? run;

    private MarkdownView? words;

    private UnusableToolRequestCard? unusableReply;

    private ReplyReasoning? reasoning;

    // The turn's work as one list, on the turn's first message.
    private WorkLedger? ledger;

    private WorkLedger? ledgerAfter;

    private ReplySources? sources;

    private StackPanel? tools;

    private StackPanel? files;

    private Facet? bubble;

    private RuleSuggestionCard? suggestion;

    private OutreachRow? outreach;

    private OutreachCardViewModel? outreachModel;

    private RuleSuggestionCardViewModel? suggestionModel;

    private QuoteAbove? quoteAbove;

    // A bot's words, where the theme sets both sides of a conversation in bubbles.
    private Facet? reply;

    private StackPanel? replyBody;

    private TextBlock? said;

    private TextBlock? sentBy;

    private CopyButton? messageCopy;

    // The way to the message's menu, on the message's own line beside its copy and its time, so it is plain whose it is.
    private IconButton? messageMore;

    private TextSelectionPopover? textSelection;

    // What another system sent with a routine's call: outside material, so it stands apart from the words and is
    // closed until a person opens it, and a long body is held in a bounded block.
    private Disclosure? received;

    private CodeBlock? receivedBody;

    private TextBlock? pending;

    private FlowPanel? queueRow;

    private Button? steer;

    private Flyout? timestampDetail;

    private ReplyFooter? footer;

    private MessageVersions? versions;

    private StackPanel? editor;

    private TextArea? edit;

    private Button? sendEdit;

    private Button? cancelEdit;

    // The menu of what a message can be asked to do. A right-click, a long press and Shift+F10 open it too.
    private Menu? more;

    // The reactions on the message: the bar at the top of the menu, and the chips under it.
    private ReactionBar? reactionBar;

    private ReactionChips? reactions;

    private StackPanel? bodyColumn;

    private StackPanel? answerColumn;

    private Grid? fromGrid;

    private FlowPanel? byline;

    private IReadOnlyList<MessageAction> menuActions = [];

    private bool menuFromPerson;

    private bool menuSynced;

    private bool showsMoreButton;

    private bool hasOutreachLayout;

    private Editing editing;

    private ChatEntryShape? shape;

    private ChatMessage? shown;

    private ChatEntryParameters? with;

    private Guid? usageRun;

    private ReplyUsageViewModel? usageModel;

    private TextBlock? metrics;

    private Guid? metricsRun;

    private bool moment;

    private ConversationStyle? laidStyle;

    private string? runAddress;

    private string? entryName;

    private string? timestampFull;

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

        // The focus is read once it has settled: on its way from one part of a reply to the next it is nowhere.
        GotFocus += (_, _) => ShowFocus();
        LostFocus += (_, _) => DispatcherQueue.TryEnqueue(ShowFocus);
        timestamp.Content = timeLabel;
        actionsAndTime.Children.Add(timestamp);
        messageTail.Children.Add(actionsAndTime);
        AutomationProperties.SetAutomationId(timestamp, "MessageTimestamp");
        timestamp.Click += (_, _) => ShowTimestampDetail();
        Loaded += (_, _) => RefreshTimestamp();
        Tapped += Pressed;
        KeyDown += KeyPressed;
        AddHandler(RightTappedEvent, new RightTappedEventHandler(RightPressed), handledEventsToo: true);
        AddHandler(HoldingEvent, new HoldingEventHandler(Held), handledEventsToo: true);
        SizeChanged += (_, _) => Fit();
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    /// <summary>Raised when a press showed this older reply's actions: the list then hides another's.</summary>
    public event Action<ChatEntry>? Pinned;

    internal DateTimeOffset? Timestamp => shown?.At;

    /// <summary>True for an older reply that keeps actions out of sight until asked: it opens and closes.</summary>
    internal bool Reveals => reveals;

    /// <summary>True while an older reply's actions are in view.</summary>
    internal bool ActionsShown => footer?.Visibility is Visibility.Visible || run?.Visibility is Visibility.Visible;

    #endregion

    #region Public Methods

    /// <summary>
    /// Shows a message, or what changed of the one already shown: text that arrived, a call that moved on. A message
    /// of an older reply (<paramref name="isNewest"/> false) keeps its actions out of sight until asked.
    /// </summary>
    public void Show(ChatMessage message, ChatEntryParameters parameters, bool isMoment = false, bool isNewest = true)
    {
        var style = parameters.Style ?? ThemeTokens.Current.Surfaces.Conversation;
        var asBefore = parameters == with && isMoment == moment && isNewest == newest && style == laidStyle;
        if (asBefore && Same(message, shown))
        {
            return;
        }

        // Tinted personal bubbles require secondary ink for contrast. Replies use the quieter caption color.
        timestamp.Ink = message.FromPerson ? "DvText2" : "DvText3";
        (shown, with, moment, newest) = (message, parameters, isMoment, isNewest);
        RefreshTimestamp();
        if (!parameters.ShowReplyMetrics || metricsRun != message.RunId || !ChatRows.OffersUsage(message, parameters.LoadUsage is not null)
            || message.Streaming || message.FromPerson)
        {
            metricsRun = null;
            metrics?.Visibility = Visibility.Collapsed;
            messageLine.Below = false;
        }

        var wanted = ChatRows.Shape(message, parameters.Compact);
        var hasOutreach = !message.FromPerson && message.Outreach is not null;

        // A theme may set a conversation another way, so what is laid out is for the shape and the style both.
        if (wanted != shape || style != laidStyle || hasOutreach != hasOutreachLayout)
        {
            (shape, laidStyle, hasOutreachLayout) = (wanted, style, hasOutreach);
            ring.Child = Lay(wanted, style is ConversationStyle.Bubbles, hasOutreach);
        }

        var accessible = ChatRows.EntryName(message, parameters.BotName, parameters.Asker);
        if (entryName != accessible)
        {
            entryName = accessible;
            AutomationProperties.SetName(this, accessible);
        }

        Describe(message, parameters);
        IsTabStop = isMoment || reveals || menuActions.Count > 0 || ChatRows.ReactionKeys(message).Count > 0;

        // Words further on in a turn hang close under the message above; one with nothing left to show takes no room.
        Margin = shape is ChatEntryShape.Continued ? new(0, Tokens.Number("DvSpace2") - MessageList.EntryGap, 0, 0) : new(0);
        Visibility = Shown(shape is not ChatEntryShape.Continued || HasAnyShown());
        Fit();
        Paint();
    }

    /// <summary>Puts the focus on the message a link named, so a keyboard or a screen reader lands there too.</summary>
    public void Land() => Focus(FocusState.Programmatic);

    internal bool HasRequest => shown is not null && BotLookState.Of(shown) is AvatarState.Waiting;

    /// <summary>Hides the actions a press showed, for when a press shows another reply's.</summary>
    public void Unpin() => Pin(false);

    #endregion

    #region Internal Methods

    /// <summary>Called by the list for visible rows only. A late read cannot label a different reply.</summary>
    internal void ShowMetrics()
    {
        if (with is not { ShowReplyMetrics: true, LoadUsage: not null } options
            || shown is not { Streaming: false, FromPerson: false, RunId: { } id } message
            || !ChatRows.OffersUsage(message, true) || metricsRun == id)
        {
            return;
        }

        metricsRun = id;
        if (UsageFor(message, options) is { } usage)
        {
            _ = ReadMetrics(id, usage);
        }
    }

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

    internal void RefreshTimestamps()
    {
        RefreshTimestamp();
        if (tools is null)
        {
            return;
        }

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

    internal bool FocusAnsweredCall(Guid callId, Action<FrameworkElement>? showCard = null)
    {
        if (Visibility is not Visibility.Visible)
        {
            return false;
        }

        if (ledger?.FocusCall(callId) is true || ledgerAfter?.FocusCall(callId) is true)
        {
            return true;
        }

        var card = tools?.Children.OfType<CardCall>().FirstOrDefault(entry => entry.CallId == callId);
        if (card is null)
        {
            return false;
        }

        card.TakeFocus();
        showCard?.Invoke(card);
        return true;
    }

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
        Detach(bubble, suggestion, outreach, reply, sentBy, received, queueRow, plate, head, name, run,
            messageTail, messageLine, said);
        fromGrid = null;
        byline = null;
        answerColumn = null;
        bodyColumn = null;
        words?.HorizontalAlignment = HorizontalAlignment.Stretch;

        return wanted switch
        {
            ChatEntryShape.Person => PersonColumn(),
            ChatEntryShape.Tools => ToolsColumn(),
            ChatEntryShape.Compact => CompactColumn(),
            ChatEntryShape.Continued => Continued(bubbles || hasOutreach),
            _ => bubbles ? SpokenInBubbles() : Spoken(hasOutreach),
        };
    }

    private StackPanel PersonColumn()
    {
        var text = EnsureSaid();
        var surface = EnsureBubble();
        surface.Children.Add(WithTime(text));
        answerColumn = new() { Spacing = 0, HorizontalAlignment = HorizontalAlignment.Right };
        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncPersonChildren();
        return bodyColumn;
    }

    private StackPanel ToolsColumn()
    {
        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncToolsChildren();
        return bodyColumn;
    }

    private StackPanel CompactColumn()
    {
        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncCompactChildren();
        return bodyColumn;
    }

    // Words further on in a turn hang under its head, in line with its words: the work done since the words before,
    // the words, the work after them at the turn's end, what they cite, the calls that stay cards, and the footer where
    // the reply ends.
    private StackPanel Continued(bool inBubble)
    {
        if (inBubble)
        {
            PrepareBubble(includeOutreach: hasOutreachLayout);
        }

        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncContinuedChildren(inBubble);
        return bodyColumn;
    }

    // Keep the activity link with the name. The head keeps its place if the link wraps under a long name.
    private Grid From(bool withHead)
    {
        // A surface no one sees, so a press between the name and the link is a press on this line.
        var from = new Grid
        {
            ColumnSpacing = Tokens.Number("DvSpace2"),
            Background = Tokens.Transparent,
        };
        if (withHead)
        {
            from.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            from.Children.Add(EnsureHead());
        }

        byline = new() { Gap = Tokens.Number("DvSpace2"), VerticalAlignment = VerticalAlignment.Center };
        Grid.SetColumn(byline, from.ColumnDefinitions.Count);
        from.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        byline.Children.Add(EnsureName());
        if (run is not null)
        {
            byline.Children.Add(run);
        }

        from.Children.Add(byline);
        fromGrid = from;
        return from;
    }

    // A bot's words in a surface of their own, as wide as they need and no wider than a person's.
    private Facet PrepareBubble(bool includeOutreach)
    {
        var surface = EnsureReply();
        var body = replyBody!;
        var line = WithTime(EnsureWords());
        if (includeOutreach)
        {
            SyncChildren(body, HorizontalAlignment.Stretch, line, EnsureOutreach());
        }
        else
        {
            SyncChildren(body, HorizontalAlignment.Stretch, line);
        }

        surface.HorizontalAlignment = HorizontalAlignment.Left;
        return surface;
    }

    private MessageTimeLine WithTime(FrameworkElement text)
    {
        if (messageLine.Children.Count != 2 || !ReferenceEquals(messageLine.Children[0], text)
            || !ReferenceEquals(messageLine.Children[1], messageTail))
        {
            Detach(text, messageTail);
            messageLine.Children.Clear();
            messageLine.Children.Add(text);
            messageLine.Children.Add(messageTail);
        }

        return messageLine;
    }

    // A bot's words where both sides speak in bubbles: its head, small, before its name over the turn's first bubble,
    // then what it reasoned or the work before its words, the words and actions in their bubble, and under it
    // at the full width the remaining work, sources, calls that stay cards and files.
    private StackPanel SpokenInBubbles()
    {
        var avatar = EnsureHead();
        avatar.Size = (int)Tokens.Number("DvAvatar32");
        avatar.VerticalAlignment = VerticalAlignment.Center;
        From(withHead: true);
        PrepareBubble(includeOutreach: hasOutreachLayout);
        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncBotChildren(inBubble: true);
        return bodyColumn;
    }

    // The plate and name share the first row. Fit moves the words below both in a narrow pane.
    private Grid Spoken(bool hasOutreach)
    {
        var avatar = EnsureHead();
        avatar.Size = (int)Tokens.Number("DvAvatar48");
        var avatarPlate = EnsurePlate();
        if (!avatarPlate.Children.Contains(avatar))
        {
            avatarPlate.Children.Add(avatar);
        }

        var from = From(withHead: false);
        if (hasOutreach)
        {
            PrepareBubble(includeOutreach: true);
        }

        bodyColumn = new() { Spacing = Tokens.Number("DvSpace2") };
        SyncBotChildren(inBubble: hasOutreach);

        var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2"), RowSpacing = Tokens.Number("DvSpace1") };
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.RowDefinitions.Add(new() { Height = GridLength.Auto });
        row.RowDefinitions.Add(new() { Height = GridLength.Auto });
        Grid.SetColumn(from, 1);
        Grid.SetRow(bodyColumn, 1);
        row.Children.Add(avatarPlate);
        row.Children.Add(from);
        row.Children.Add(bodyColumn);
        return row;
    }

    private void SyncLayoutChildren()
    {
        if (bodyColumn is null || shape is not { } current)
        {
            return;
        }

        var bubbles = laidStyle is ConversationStyle.Bubbles;
        switch (current)
        {
            case ChatEntryShape.Person:
                SyncPersonChildren();
                break;
            case ChatEntryShape.Tools:
                SyncToolsChildren();
                break;
            case ChatEntryShape.Compact:
                SyncCompactChildren();
                break;
            case ChatEntryShape.Continued:
                SyncContinuedChildren(bubbles || hasOutreachLayout);
                break;
            default:
                SyncBotChildren(bubbles || hasOutreachLayout);
                break;
        }
    }

    private void SyncPersonChildren()
    {
        if (answerColumn is null || bodyColumn is null)
        {
            return;
        }

        SyncChildren(answerColumn, HorizontalAlignment.Right, quoteAbove, bubble, suggestion, editor);
        suggestion?.HorizontalAlignment = HorizontalAlignment.Stretch;

        SyncChildren(bodyColumn, HorizontalAlignment.Right, answerColumn, reactions, sentBy, received, files, queueRow, versions);
    }

    private void SyncToolsChildren() =>
        SyncChildren(bodyColumn!, HorizontalAlignment.Stretch, tools, sources, files, reactions, messageTail, versions);

    private void SyncCompactChildren() =>
        SyncChildren(
            bodyColumn!,
            HorizontalAlignment.Stretch,
            reasoning,
            ledger,
            quoteAbove,
            WithTime(EnsureWords()),
            editor,
            unusableReply,
            ledgerAfter,
            sources,
            tools,
            files,
            reactions);

    private void SyncContinuedChildren(bool inBubble)
    {
        FrameworkElement content = inBubble ? reply! : WithTime(EnsureWords());
        SyncChildren(
            bodyColumn!,
            HorizontalAlignment.Stretch,
            ledger,
            quoteAbove,
            content,
            reactions,
            editor,
            unusableReply,
            ledgerAfter,
            sources,
            tools,
            files,
            FooterBelow());
        if (inBubble && reply is not null)
        {
            reply.HorizontalAlignment = HorizontalAlignment.Left;
        }
    }

    private void SyncBotChildren(bool inBubble)
    {
        FrameworkElement content = inBubble ? reply! : WithTime(EnsureWords());
        SyncChildren(
            bodyColumn!,
            HorizontalAlignment.Stretch,
            laidStyle is ConversationStyle.Document ? null : fromGrid,
            reasoning,
            ledger,
            quoteAbove,
            content,
            reactions,
            editor,
            unusableReply,
            ledgerAfter,
            sources,
            tools,
            files,
            FooterBelow());
        if (inBubble && reply is not null)
        {
            reply.HorizontalAlignment = HorizontalAlignment.Left;
        }
    }

    // A reply's actions sit between copy and more on the same wrapping line as its time. A turn without
    // visible words (such as an unusable response) still needs those actions below its cards.
    private ReplyFooter? FooterBelow()
    {
        if (footer is null || words?.Visibility is not Visibility.Visible || messageLine.Visibility is not Visibility.Visible)
        {
            return footer;
        }

        if (!ReferenceEquals(footer.Parent, actionsAndTime))
        {
            Detach(footer);
            actionsAndTime.Children.Insert(messageCopy is null ? 0 : 1, footer);
        }

        return null;
    }

    private static void SyncChildren(StackPanel panel, HorizontalAlignment side, params FrameworkElement?[] ordered)
    {
        var slot = 0;
        foreach (var part in ordered)
        {
            if (part is null)
            {
                continue;
            }

            if (slot < panel.Children.Count && ReferenceEquals(panel.Children[slot], part))
            {
                slot++;
                continue;
            }

            if (!ReferenceEquals(part.Parent, panel))
            {
                (part.Parent as Panel)?.Children.Remove(part);
            }
            else
            {
                panel.Children.Remove(part);
            }

            part.HorizontalAlignment = side;
            panel.Children.Insert(slot, part);
            slot++;
        }

        while (panel.Children.Count > slot)
        {
            panel.Children.RemoveAt(panel.Children.Count - 1);
        }
    }

    private static void Detach(params FrameworkElement?[] parts)
    {
        foreach (var part in parts)
        {
            if (part is not null)
            {
                (part.Parent as Panel)?.Children.Remove(part);
            }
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

        var most = Math.Floor(with.Compact ? ActualWidth : ActualWidth * BubbleShare);
        if (quoteAbove is not null && quoteAbove.MaxWidth != most)
        {
            quoteAbove.MaxWidth = most;
        }

        if (bubble is not null && bubble.MaxWidth != most)
        {
            bubble.MaxWidth = most;
        }

        if (sentBy is not null && sentBy.MaxWidth != most)
        {
            sentBy.MaxWidth = most;
        }

        if (received is not null && received.MaxWidth != most)
        {
            received.MaxWidth = most;
        }

        if (reply is not null && reply.MaxWidth != most)
        {
            reply.MaxWidth = most;
        }

        if (reactions is not null && reactions.MaxWidth != most)
        {
            reactions.MaxWidth = most;
        }

        // In a side chat the pane can be narrow even on a desktop. Keep the head with the name above the
        // document in that case, so the gutter takes no space from the words or cards below it.
        var wide = ActualWidth >= MessageList.WideEntryWidth;
        if (laidStyle is ConversationStyle.Document && shape is ChatEntryShape.Bot
            && head is not null && plate is not null && bodyColumn is not null)
        {
            head.Size = (int)Tokens.Number(wide ? "DvAvatar48" : "DvAvatar32");
            Grid.SetRowSpan(plate, wide ? 2 : 1);
            Grid.SetColumn(bodyColumn, wide ? 1 : 0);
            Grid.SetColumnSpan(bodyColumn, wide ? 1 : 2);
        }

        var under = laidStyle is ConversationStyle.Bubbles
            ? 0
            : Tokens.Number("DvAvatar48") + (2 * Tokens.Number("DvSpace1")) + Tokens.Number("DvSpace2");
        var isHandoffNote = shown?.Tools.Any(tool => tool.Delegation is { IsNote: true }) is true;
        var inset = shape is ChatEntryShape.Tools && !with.Compact && !isHandoffNote && wide ? under : 0;

        // Words further on in a turn line up with the turn's words, beside where its head stands.
        if (shape is ChatEntryShape.Continued && ring.Child is FrameworkElement laid)
        {
            laid.Margin = new(wide ? under : 0, 0, 0, 0);
        }

        var most2 = shape is ChatEntryShape.Person ? most : double.PositiveInfinity;

        if (tools is not null && tools.Margin.Left != inset)
        {
            tools.Margin = new(inset, 0, 0, 0);
        }

        var toolsInset = shape is ChatEntryShape.Tools ? inset : 0;
        if (sources is not null && sources.Margin.Left != toolsInset)
        {
            sources.Margin = new(toolsInset, 0, 0, 0);
        }

        if (files is not null)
        {
            if (files.Margin.Left != toolsInset)
            {
                files.Margin = new(toolsInset, 0, 0, 0);
            }

            if (files.MaxWidth != most2)
            {
                files.MaxWidth = most2;
            }
        }
    }

    #endregion

    #region Showing

    private void Describe(ChatMessage message, ChatEntryParameters parameters)
    {
        if (message.Quote is not null)
        {
            EnsureQuoteAbove().Show(message.Quote, parameters.BotName, alignRight: message.FromPerson);
        }
        else
        {
            quoteAbove?.Show(null, parameters.BotName, alignRight: message.FromPerson);
        }

        editing = editing switch
        {
            Editing.Resend when message.MayResend || message.MayEdit => Editing.Resend,
            Editing.Text when message.MayChangeText => Editing.Text,
            _ => Editing.None,
        };

        if (message.FromPerson)
        {
            var text = EnsureSaid();
            text.Text = message.Text;
            text.Visibility = Shown(message.Text.Length > 0 && editing is Editing.None);
            var surface = EnsureBubble();
            surface.Visibility = Shown(text.Visibility is Visibility.Visible || message.At is not null);
            messageLine.Visibility = surface.Visibility;

            if (message.SentBy is not null)
            {
                var line = EnsureSentBy();
                line.Text = message.SentBy;
                line.Visibility = Visibility.Visible;
            }
            else if (sentBy is not null)
            {
                sentBy.Text = string.Empty;
                sentBy.Visibility = Visibility.Collapsed;
            }

            if (message.ReceivedWithCall is not null)
            {
                var disclosure = EnsureReceived();
                disclosure.Visibility = Visibility.Visible;
                receivedBody!.Code = message.ReceivedWithCall.Length > 0 ? message.ReceivedWithCall : ChatRows.NothingReceived;
            }
            else
            {
                received?.Visibility = Visibility.Collapsed;
            }

            if (message.Pending)
            {
                var waiting = EnsurePending();
                waiting.Text = message.Steers ? ChatRows.Pending(parameters.BotName) : "Queued for the next run.";
                waiting.Visibility = Visibility.Visible;
            }
            else
            {
                pending?.Visibility = Visibility.Collapsed;
            }

            if (message.CanSteer && parameters.Steer is not null && parameters.ActiveRunId == message.SteerableRunId)
            {
                EnsureSteer().Visibility = Visibility.Visible;
            }
            else
            {
                steer?.Visibility = Visibility.Collapsed;
            }

            queueRow?.Visibility = Shown(message.Pending || steer?.Visibility is Visibility.Visible);
        }
        else
        {
            if (head is not null)
            {
                head.BotName = parameters.BotName;
                head.Hue = parameters.BotHue;
                head.ImageUrl = parameters.BotPicture;
                UpdateExpression();
            }

            name?.Text = parameters.BotName;

            runAddress = parameters.RunAddress is { } address && message.ActivityRunId is { } activityRunId ? address(activityRunId) : null;
            run?.Address = runAddress;

            leads = runAddress is not null && shape is ChatEntryShape.Bot;

            var unusable = message.UnusableToolRequest;
            if (message.Text.Length > 0 && !unusable)
            {
                var markdown = EnsureWords();
                markdown.Streaming = message.Streaming;
                markdown.Text = message.Text;
            }

            var wordsVisible = message.Text.Length > 0 && !unusable && editing is not Editing.Text;
            words?.Visibility = Shown(wordsVisible);

            var showsWords = wordsVisible || ChatRows.TimeStandsAlone(message, shape);
            reply?.Visibility = Shown(showsWords || message.Outreach is not null);

            messageLine.Visibility = Shown(showsWords);

            if (unusable)
            {
                var card = EnsureUnusableReply();
                card.Visibility = Visibility.Visible;
                card.MessageKey = message.Key;
                card.BotName = parameters.BotName;
                card.OriginalResponse = message.Text;
                card.CanRetry = ChatRows.OffersUnusableRetry(message, parameters.Regenerate is not null);
            }
            else
            {
                unusableReply?.Visibility = Visibility.Collapsed;
            }

            // In a turn, the reasoning and the calls that fold are rows of the work between the bot's words.
            var inTurn = message.Ledger is not null || message.LedgerAfter is not null || message.ContinuesTurn;
            if (message.Reasoning is { } reasoned && !inTurn)
            {
                var block = EnsureReasoning();
                block.Visibility = Visibility.Visible;
                block.Show(reasoned, message.Thinking);
            }
            else
            {
                reasoning?.Visibility = Visibility.Collapsed;
            }

            ShowWork(ref ledger, message.Ledger, parameters);
            ShowWork(ref ledgerAfter, message.LedgerAfter, parameters);

            if (message.Sources.Count > 0)
            {
                var block = EnsureSources();
                block.Sources = message.Sources;
                block.Visibility = Visibility.Visible;
            }
            else if (sources is not null)
            {
                sources.Sources = [];
                sources.Visibility = Visibility.Collapsed;
            }
        }

        if (editing is not Editing.None)
        {
            EnsureEditor();
            editor!.Visibility = Visibility.Visible;
            edit!.Label = editing is Editing.Text ? ChatRows.EditTextFieldName(message, parameters.BotName) : ChatRows.EditFieldName(parameters.BotName);
            edit.Hint = editing is Editing.Text ? ChatRows.EditTextHint(message, parameters.BotName) : ChatRows.EditHint(parameters.BotName);
            sendEdit!.Content = editing is Editing.Text ? ChatRows.SaveTextLabel : ChatRows.SendEditLabel;
        }
        else
        {
            editor?.Visibility = Visibility.Collapsed;
        }

        ShowMessageCopy(message);

        var inTurnForCards = !message.FromPerson && (message.Ledger is not null || message.LedgerAfter is not null || message.ContinuesTurn);
        List<ToolCard> cards = message.Tools.Count == 0
            ? []
            : [.. message.Tools.Where(tool => !inTurnForCards || !TurnLedger.Folds(tool))];
        if (cards.Count > 0)
        {
            var panel = EnsureTools();
            Keyed.Sync(panel, cards, tool => $"{tool.Id}:{ChatRows.Shape(tool, parameters.Takeovers)}", tool => Card(tool, parameters), (card, tool) => Tell(card, tool, parameters));
            panel.Visibility = Visibility.Visible;
        }
        else if (tools is not null)
        {
            if (tools.Children.Count > 0)
            {
                tools.Children.Clear();
            }

            tools.Visibility = Visibility.Collapsed;
        }

        if (message.Files.Count > 0)
        {
            var panel = EnsureFiles();
            Keyed.Sync(panel, message.Files, file => file.Id.ToString(), _ => new FileCard(), (card, file) =>
            {
                card.File = file;
                card.ReadWhole = parameters.ReadWhole;
                card.HorizontalAlignment = message.FromPerson ? HorizontalAlignment.Right : HorizontalAlignment.Left;
            });
            panel.Visibility = Visibility.Visible;
        }
        else if (files is not null)
        {
            if (files.Children.Count > 0)
            {
                files.Children.Clear();
            }

            files.Visibility = Visibility.Collapsed;
        }

        ShowMenuState(message, parameters);
        ShowReactions(message, parameters);
        ShowSuggestion(message.FromPerson && message.Owned ? message.Suggestion : null);
        ShowOutreach(message.FromPerson ? null : message.Outreach);
        ShowFooterAndVersions(message, parameters);

        var reactionKeys = ChatRows.ReactionKeys(message);
        reveals = ChatRows.RevealsActions(message, newest, hasFooter, leads);
        pinned = pinned && reveals;
        IsTabStop = moment || reveals || menuActions.Count > 0 || reactionKeys.Count > 0;
        ShowActions();
        SyncLayoutChildren();
    }

    private void ShowOutreach(OutreachCardViewModel? card)
    {
        if (ReferenceEquals(outreachModel, card))
        {
            return;
        }

        outreachModel = card;
        if (card is not null)
        {
            EnsureOutreach().Show(card);
        }
        else
        {
            outreach?.Show(null);
        }
    }

    private void ShowSuggestion(RuleSuggestionCardViewModel? card)
    {
        if (ReferenceEquals(suggestionModel, card))
        {
            return;
        }

        suggestionModel = card;
        if (card is not null)
        {
            EnsureSuggestion().Show(card);
        }
        else
        {
            suggestion?.Show(null);
        }
    }

    // What the message can be asked to do: its menu. The button stands in the line under the message where it shows
    // one, and a right-click, a long press or Shift+F10 opens the same menu on any message.
    private void ShowMenuState(ChatMessage message, ChatEntryParameters parameters)
    {
        var actions = ChatRows.MessageActions(
            message,
            parameters.Edit is not null,
            parameters.Regenerate is not null,
            parameters.Delete is not null,
            parameters.ChangeText is not null,
            parameters.Reply is not null,
            editing is not Editing.None,
            parameters.Fork is not null);

        // Work handed to another bot is read-only here: its messages belong to another conversation.
        if (parameters.Compact)
        {
            actions = [];
        }

        if (!actions.SequenceEqual(menuActions) || message.FromPerson != menuFromPerson)
        {
            (menuActions, menuFromPerson, menuSynced) = (actions, message.FromPerson, false);
        }

        // A reply's actions can fill a footer of their own, even between other messages in the same bot turn.
        var inRow = message.FromPerson || shape is not (ChatEntryShape.Compact or ChatEntryShape.Tools)
            && (message.Text.Length > 0 && actions.Contains(MessageAction.Reply)
                || ChatRows.FooterParts(message, parameters.Regenerate is not null,
                    parameters.ShowVersion is not null, parameters.LoadUsage is not null).Count > 0);
        showsMoreButton = inRow && ChatRows.ShowsMoreButton(message, actions);
        ShowMessageMore(message, parameters);

        if (more is not null)
        {
            SyncMoreControl(message, parameters);
        }
    }

    private void ShowMessageMore(ChatMessage message, ChatEntryParameters parameters)
    {
        if (!showsMoreButton || editing is not Editing.None)
        {
            messageMore?.Visibility = Visibility.Collapsed;
            return;
        }

        if (messageMore is null)
        {
            messageMore = new()
            {
                Icon = IconName.More,
                IconSize = (int)Tokens.Number("DvIcon16"),
                Ink = timestamp.Ink,
                VerticalAlignment = VerticalAlignment.Center,
            };
            messageMore.Click += (_, _) => OpenMenu(null);
            actionsAndTime.Children.Insert(actionsAndTime.Children.Count - 1, messageMore);
        }

        messageMore.Label = ChatRows.MoreName(message, parameters.BotName);
        messageMore.Visibility = Visibility.Visible;
    }

    private void SyncMoreControl(ChatMessage message, ChatEntryParameters parameters)
    {
        var menu = EnsureMore();
        if (!menuSynced)
        {
            menuSynced = true;
            menu.Items.Clear();

            foreach (var action in menuActions)
            {
                var item = MenuItem.Marked(ActionMark(action), ChatRows.ActionLabel(action, message), action is MessageAction.Delete);
                item.Selected += async (_, _) => await Choose(action);
                menu.Items.Add(item);

                if (action is MessageAction.Copy)
                {
                    var select = MenuItem.Marked(IconName.Emphasis, ChatRows.SelectTextLabel, opensFlyout: true);
                    select.Selected += (_, _) => SelectText();
                    menu.Items.Add(select);
                }
            }
        }

        menu.Label = ChatRows.MoreName(message, parameters.BotName);
        SyncReactionBar(message, parameters);
    }

    // The bar sits at the top of the menu, and the chips under the message. A message that does not take reactions
    // has neither: one still arriving, waiting to be sent, kept from the bot, or not stored yet.
    private void ShowReactions(ChatMessage message, ChatEntryParameters parameters)
    {
        var takes = ChatRows.ReactionKeys(message).Count > 0;
        Func<string, Task>? react = takes && parameters.React is not null
            ? key => ChooseReaction(message, key)
            : null;

        if (message.Reactions.Count > 0)
        {
            EnsureReactions().Show(message, react);
        }
        else
        {
            reactions?.Show(message, react);
        }

        if (more is not null)
        {
            SyncReactionBar(message, parameters);
        }
    }

    private void SyncReactionBar(ChatMessage message, ChatEntryParameters parameters)
    {
        if (more is null)
        {
            return;
        }

        var takes = ChatRows.ReactionKeys(message).Count > 0;
        Func<string, Task>? react = takes && parameters.React is not null
            ? key => ChooseReaction(message, key)
            : null;
        if (react is null)
        {
            more.Header = null;
            return;
        }

        var bar = EnsureReactionBar();
        more.Header = bar;
        bar.Show(message, react);
    }

    private void ShowFooterAndVersions(ChatMessage message, ChatEntryParameters parameters)
    {
        if (shape is ChatEntryShape.Person or ChatEntryShape.Tools or ChatEntryShape.Compact)
        {
            hasFooter = false;
            var needsVersions = message.Versions is not null
                || (shape is not ChatEntryShape.Person && message.MayRegenerate && parameters.Regenerate is not null);
            if (needsVersions || versions is not null)
            {
                UpdateVersions(message, parameters);
            }

            return;
        }

        var parts = ChatRows.FooterParts(
            message,
            parameters.Regenerate is not null,
            parameters.ShowVersion is not null,
            parameters.LoadUsage is not null);
        hasFooter = !message.Streaming && parts.Count > 0;

        // Older bot replies keep their footer hidden until focused or tapped, so ReplyFooter, MessageVersions, and
        // Menu are deferred until the reply's actions are actually shown.
        if (footer is not null)
        {
            UpdateFooter(message, parameters, parts);
        }
    }

    private void UpdateFooter(ChatMessage message, ChatEntryParameters parameters, IReadOnlyList<FooterPart>? precomputedParts = null)
    {
        var bar = EnsureFooter();
        var needsVersions = message.Versions is not null || versions is not null;
        if (needsVersions)
        {
            UpdateVersions(message, parameters);
            if (versions is not null)
            {
                bar.Hold(versions);
            }
        }

        bar.Model = UsageFor(message, parameters);
        bar.OnRegenerate = parameters.Regenerate is not null ? Act : null;
        var parts = precomputedParts ?? ChatRows.FooterParts(
            message,
            parameters.Regenerate is not null,
            parameters.ShowVersion is not null,
            parameters.LoadUsage is not null);
        bar.Show(message.Text, parts, ChatRows.StoredId(message));
        hasFooter = !message.Streaming && bar.HasAny;
    }

    private void UpdateVersions(ChatMessage message, ChatEntryParameters parameters)
    {
        var control = EnsureVersions();
        control.ShowVersion = parameters.ShowVersion;
        control.OffersReplyAction = shape is not (ChatEntryShape.Bot or ChatEntryShape.Continued);
        control.OnAct = (message.FromPerson ? parameters.Edit is not null : parameters.Regenerate is not null) ? () => Act() : null;
        control.Show(message);
        control.Visibility = Shown(control.HasAny && editing is Editing.None);
    }

    private async Task ChooseReaction(ChatMessage message, string key)
    {
        if (!Guid.TryParse(message.Key, out var id))
        {
            return;
        }

        more?.Close();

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
            case MessageAction.Fork:
                await (parameters.Fork?.Invoke(id) ?? Task.CompletedTask);
                break;
            default:
                await (parameters.Delete?.Invoke(id) ?? Task.CompletedTask);
                break;
        }
    }

    private void SelectText()
    {
        if (shown is not { } message || with is not { } parameters)
        {
            return;
        }


        more?.Close();
        (textSelection ??= new()).Open(this, message.Text, ChatRows.SelectionFieldName(message, parameters.BotName));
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
        MessageAction.Fork => IconName.SideChats,
        _ => IconName.Remove,
    };

    private bool OpenMenu(Windows.Foundation.Point? place)
    {
        if (shown is not { } message || with is not { } parameters
            || !ChatRows.OpensMenu(message, menuActions) || editing is not Editing.None)
        {
            return false;
        }

        SyncMoreControl(message, parameters);

        // Without a place (the button, or the keyboard) the list opens at the message's own button where it shows one.
        if (place is null && messageMore is { Visibility: Visibility.Visible, IsLoaded: true })
        {
            more!.OpenAt(messageMore);
        }
        else
        {
            more!.OpenAtPoint(this, place);
        }

        return true;
    }

    // The newest reply keeps its actions in view. An older one shows them while asked: the keyboard's focus is in it,
    // a press showed them, or the popover of what it used is open. Actions that go while the focus is on one of them
    // leave the focus on the reply, not on a control that is no longer there.
    private void ShowActions()
    {
        var asked = ChatRows.ShowsActions(newest, focusWithin || pinned || footer?.UsageOpen is true);
        var before = ActionsShown;
        var (footerShown, runShown) = (hasFooter && asked, leads && asked);

        if ((!footerShown && footer is not null && Focused(footer) is not null)
            || (!runShown && run is not null && Focused(run) is not null))
        {
            var focused = (footer is not null ? Focused(footer) : null) ?? (run is not null ? Focused(run) : null);
            Focus(focused!.FocusState is FocusState.Pointer ? FocusState.Pointer : FocusState.Programmatic);
        }

        if (footerShown && footer is null && shown is not null && with is not null)
        {
            UpdateFooter(shown, with);
            SyncLayoutChildren();
        }

        if (runShown && run is null)
        {
            EnsureRun();
        }

        footer?.Visibility = Shown(footerShown);

        if (run is not null)
        {
            run.Address = runAddress;
            run.Visibility = Shown(runShown);
        }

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
        EnsureEditor();
        edit!.Value = message.Text;
        Describe(message, parameters);
        Pieces.FocusWhenShown(edit, edit.TakeFocus);
    }

    private async Task SendEdit()
    {
        if (shown is not { } message || edit is null || !Guid.TryParse(message.Key, out var id) || string.IsNullOrWhiteSpace(edit.Value))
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
        if (messageMore is { Visibility: Visibility.Visible })
        {
            Pieces.FocusWhenShown(messageMore, messageMore.TakeFocus);
        }
        else if (versions is not null)
        {
            Pieces.FocusWhenShown(versions, versions.TakeFocus);
        }
    }

    // One view model for a run, kept while the reply is of that run: its words arrive again with the model that wrote
    // them, and what was read must not be lost with the first of them.
    private ReplyUsageViewModel? UsageFor(ChatMessage message, ChatEntryParameters parameters)
    {
        var offered = ChatRows.OffersUsage(message, parameters.LoadUsage is not null) ? message.RunId : null;

        if (offered != usageRun)
        {
            usageRun = offered;
            usageModel = offered is { } runId
                ? new(runId, parameters.LoadUsage!, Log.For<ReplyFooter>(), message.Model)
                : null;
        }

        usageModel?.Model = message.Model;
        return usageModel;
    }

    private async Task ReadMetrics(Guid id, ReplyUsageViewModel usage)
    {
        if (usage.Detail is null)
        {
            await usage.Read();
        }

        if (id != metricsRun || usage.Detail is not { } detail || detail.RunId != id)
        {
            return;
        }

        if (metrics is null)
        {
            metrics = Styles.Text(null, "DvTextCaption");
            metrics.VerticalAlignment = VerticalAlignment.Center;
            metrics.TextWrapping = TextWrapping.Wrap;
            metrics.Margin = new(0, Tokens.Number("DvSpace1"), 0, 0);
            metrics.WhenShownOrRethemed(() => metrics.Foreground = Tokens.Brush(metrics, "DvText3"));
            messageTail.Children.Insert(0, metrics);
        }

        messageLine.Below = true;
        metrics.Text = ReplyUsageViewModel.Metrics(detail);
        metrics.Visibility = Visibility.Visible;
        AutomationProperties.SetName(metrics, ReplyUsageViewModel.MetricsName(detail));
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
            Style = parameters.Style,
            Decide = parameters.Decide,
            ReadScreen = parameters.ReadScreen,
            ReadWhole = parameters.ReadWhole,
            Takeovers = ChatRows.ForBotBeneath(parameters.Takeovers, work),
        };

        Keyed.Sync(column, work.Work, entry => entry.Key, _ => new ChatEntry(), (entry, message) => entry.Show(message, beneath));
        return column;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private static void ShowWork(ref WorkLedger? slot, IReadOnlyList<LedgerStep>? work, ChatEntryParameters parameters)
    {
        if (work is not null)
        {
            slot ??= new();
            slot.Visibility = Visibility.Visible;
            slot.Parameters = parameters;
            slot.Show(work);
        }
        else
        {
            slot?.Visibility = Visibility.Collapsed;
        }
    }

    private void RefreshTimestamp()
    {
        var at = shown?.At;
        timestamp.Visibility = Shown(at is not null);
        if (at is not { } sent)
        {
            timestampFull = null;
            return;
        }

        var zone = TimeZoneInfo.Local;
        var format = with?.TimeFormat ?? MessageTimeFormat.TwelveHour;
        var label = MessageTimes.Label(sent, DateTimeOffset.UtcNow, zone, format);
        var full = MessageTimes.Full(sent, zone, format);
        if (timeLabel.Text == label && timestampFull == full)
        {
            return;
        }

        timestampFull = full;
        timestamp.Tag = full;
        timeLabel.Text = label;
        ToolTipService.SetToolTip(timestamp, full);
        AutomationProperties.SetName(timestamp, full);
        if (timestampDetail is { Content: TextBlock detail })
        {
            detail.Text = full;
        }
    }

    private void ShowTimestampDetail()
    {
        if (timestampFull is null)
        {
            return;
        }

        if (timestampDetail is null)
        {
            var detail = Styles.Text(timestampFull);
            detail.TextWrapping = TextWrapping.Wrap;
            detail.MaxWidth = Tokens.Number("DvTooltipWidth");
            timestampDetail = new() { Placement = FlyoutPlacementMode.Top, Content = detail };
        }
        else if (timestampDetail.Content is TextBlock existing)
        {
            existing.Text = timestampFull;
        }

        timestampDetail.ShowAt(timestamp);
    }

    private bool HasAnyShown()
    {
        // Only words further on in a bot's turn ask this. A suggested rule stands only under a person's words, and its
        // card keeps itself visible while empty, so it is not counted here.
        return hasFooter
            || words?.Visibility is Visibility.Visible
            || unusableReply?.Visibility is Visibility.Visible
            || sources?.Visibility is Visibility.Visible
            || tools?.Visibility is Visibility.Visible
            || files?.Visibility is Visibility.Visible
            || reactions?.Visibility is Visibility.Visible
            || outreach?.Visibility is Visibility.Visible;
    }

    private void Paint()
    {
        var clear = Tokens.Transparent;
        var bubbles = laidStyle is ConversationStyle.Bubbles;
        var ringed = (moment || reveals) && FocusState is not FocusState.Unfocused;
        ring.BorderBrush = ringed ? Tokens.Brush(this, Tokens.Focus) : clear;

        plate?.Edge = shown?.Streaming is true ? Tokens.Brush(this, "DvIon") : null;

        // A bubble where both sides speak in bubbles has no line around it: its edge is its own surface.
        if (bubble is not null)
        {
            var hasPersonText = said?.Visibility is Visibility.Visible;
            bubble.Fill = hasPersonText ? Tokens.Brush(this, "DvBubble") : clear;
            bubble.Edge = bubbles || !hasPersonText ? bubble.Fill : null;
        }

        if (reply is not null)
        {
            var replyBrush = words?.Visibility is Visibility.Visible || outreachModel is not null
                ? Tokens.Brush(this, "DvBg2")
                : clear;
            reply.Fill = replyBrush;
            reply.Edge = replyBrush;
        }

        name?.Foreground = Tokens.Brush(this, "DvText");
    }

    // A conversation is worked out anew each time it changes, so a message that did not change comes as a new
    // object that says the same. Fast scalar checks reject differing messages without allocating a `with` copy.
    private static bool Same(ChatMessage message, ChatMessage? before)
    {
        if (before is null)
        {
            return false;
        }

        if (ReferenceEquals(message, before))
        {
            return true;
        }

        if (message.Key != before.Key
            || message.Text != before.Text
            || message.Streaming != before.Streaming
            || message.Pending != before.Pending
            || message.Reasoning != before.Reasoning
            || message.Thinking != before.Thinking
            || message.At != before.At
            || message.Model != before.Model
            || message.FromPerson != before.FromPerson
            || message.Tools.Count != before.Tools.Count
            || message.Files.Count != before.Files.Count
            || message.Sources.Count != before.Sources.Count)
        {
            return false;
        }

        return message with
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
            && SameLedger(message.LedgerAfter, before.LedgerAfter);
    }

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
        || (a.Id == b.Id
            && a.Phase == b.Phase
            && a.Output.Count == b.Output.Count
            && a.Facts.Count == b.Facts.Count
            && a with { Output = b.Output, Facts = b.Facts, Delegation = b.Delegation } == b
            && SameSequence(a.Output, b.Output)
            && SameSequence(a.Facts, b.Facts)
            && SameDelegation(a.Delegation, b.Delegation));

    private static bool SameDelegation(DelegationItem? a, DelegationItem? b)
    {
        if (ReferenceEquals(a, b))
        {
            return true;
        }

        if (a is null || b is null || a.Work.Count != b.Work.Count || a with { Work = b.Work } != b)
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

    #endregion

    #region Lazy Controls

    private Facet EnsurePlate() =>
        plate ??= new()
        {
            Role = FacetRole.Control,
            Padding = new(Tokens.Number("DvSpace1")),
            VerticalAlignment = VerticalAlignment.Top,
        };

    private Avatar EnsureHead() => head ??= new() { Size = 48 };

    private TextBlock EnsureName()
    {
        if (name is null)
        {
            name = Styles.Text(null, "DvTextBody");
            name.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
            name.MaxLines = 2;
            name.TextTrimming = TextTrimming.CharacterEllipsis;
            name.VerticalAlignment = VerticalAlignment.Center;
            AutomationProperties.SetAccessibilityView(name, AccessibilityView.Raw);
        }

        return name;
    }

    private Link EnsureRun()
    {
        if (run is null)
        {
            run = new()
            {
                Text = "Show activity",
                FontSize = Tokens.Number("DvText13"),
                MinHeight = Targets.Minimum,
                FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"],
            };
            byline?.Children.Add(run);
        }

        return run;
    }

    private MarkdownView EnsureWords()
    {
        if (words is null)
        {
            words = new() { HorizontalAlignment = HorizontalAlignment.Stretch };
            words.LinkPressed += LinkPressed;
        }

        return words;
    }

    private CopyButton EnsureMessageCopy()
    {
        if (messageCopy is null)
        {
            messageCopy = new()
            {
                IconSize = (int)Tokens.Number("DvIcon16"),
                Ink = timestamp.Ink,
                VerticalAlignment = VerticalAlignment.Center,
            };
            messageCopy.Text = () => shown?.Text ?? string.Empty;
            actionsAndTime.Children.Insert(0, messageCopy);
        }

        return messageCopy;
    }

    private void ShowMessageCopy(ChatMessage message)
    {
        if (message.Text.Length == 0 || editing is not Editing.None || message.UnusableToolRequest)
        {
            messageCopy?.Visibility = Visibility.Collapsed;
            return;
        }

        var copy = EnsureMessageCopy();
        copy.Label = ChatRows.CopyButtonLabel(message);
        copy.Visibility = Visibility.Visible;
    }

    private UnusableToolRequestCard EnsureUnusableReply()
    {
        if (unusableReply is null)
        {
            unusableReply = new();
            unusableReply.Retry += async (_, _) => await Act();
        }

        return unusableReply;
    }

    private ReplyReasoning EnsureReasoning() => reasoning ??= new();

    private ReplySources EnsureSources() => sources ??= new();

    private StackPanel EnsureTools() => tools ??= new() { Spacing = Tokens.Number("DvSpace2") };

    private StackPanel EnsureFiles() => files ??= new() { Spacing = Tokens.Number("DvSpace2") };

    private Facet EnsureBubble() =>
        bubble ??= new()
        {
            Padding = BubblePadding(),
            HorizontalAlignment = HorizontalAlignment.Right,
        };

    private static Thickness BubblePadding()
    {
        var inline = Tokens.Number("DvSpace3");
        return new(inline, Tokens.Number("DvSpace2"), inline, Tokens.Number("DvSpace1"));
    }

    private Facet EnsureReply()
    {
        if (reply is null)
        {
            replyBody = new() { Spacing = Tokens.Number("DvSpace2") };
            reply = new() { Padding = BubblePadding() };
            reply.Children.Add(replyBody);
        }

        return reply;
    }

    private TextBlock EnsureSaid()
    {
        if (said is null)
        {
            said = Styles.Text(null);
            said.IsTextSelectionEnabled = true;
        }

        return said;
    }

    private TextBlock EnsureSentBy()
    {
        if (sentBy is null)
        {
            sentBy = Styles.Text(null, "DvTextCaption");
            sentBy.HorizontalAlignment = HorizontalAlignment.Right;
            sentBy.TextAlignment = TextAlignment.Right;
        }

        return sentBy;
    }

    private Disclosure EnsureReceived()
    {
        if (received is null)
        {
            receivedBody = new() { Bounded = true, CopyLabel = ChatRows.CopyReceived };
            received = new() { Title = ChatRows.ReceivedWithCall, Inset = "DvSpace3", Body = receivedBody };
        }

        return received;
    }

    private Button EnsureSteer()
    {
        if (steer is null)
        {
            steer = new() { Content = "Steer now", HorizontalAlignment = HorizontalAlignment.Right };
            EnsureQueue().Children.Add(steer);
            AutomationProperties.SetName(steer, "Steer now");
            steer.Click += async (_, _) =>
            {
                if (shown is { CanSteer: true } message && ChatRows.StoredId(message) is { } id
                    && with is { Steer: { } promote, ActiveRunId: { } runId })
                {
                    await promote(id, runId);
                }
            };
        }

        return steer;
    }

    private TextBlock EnsurePending()
    {
        if (pending is null)
        {
            pending = Styles.Text(null, "DvTextCaption");
            pending.HorizontalAlignment = HorizontalAlignment.Right;
            EnsureQueue().Children.Insert(0, pending);
        }

        return pending;
    }

    private FlowPanel EnsureQueue() => queueRow ??= new() { Gap = Tokens.Number("DvSpace2") };

    private QuoteAbove EnsureQuoteAbove()
    {
        if (quoteAbove is null)
        {
            quoteAbove = new();
            quoteAbove.Pressed += QuotePressed;
        }

        return quoteAbove;
    }

    private RuleSuggestionCard EnsureSuggestion() => suggestion ??= new();

    private OutreachRow EnsureOutreach() => outreach ??= new();

    private void UpdateExpression()
    {
        if (head is not null && shown is { } message)
        {
            var state = BotLookState.Of(message);
            head.State = state is AvatarState.Rest && footer?.Reading is true ? AvatarState.Talking : state;
        }
    }

    private ReplyFooter EnsureFooter()
    {
        if (footer is null)
        {
            footer = new();
            footer.ReadingChanged += UpdateExpression;
            footer.UsageClosed += () => DispatcherQueue.TryEnqueue(ShowFocus);
        }

        return footer;
    }

    private MessageVersions EnsureVersions() => versions ??= new();

    private Menu EnsureMore() => more ??= new() { TriggerIcon = IconName.More, ShowTriggerLabel = false };

    private ReactionBar EnsureReactionBar() => reactionBar ??= new();

    private ReactionChips EnsureReactions() => reactions ??= new();

    private void EnsureEditor()
    {
        if (editor is not null)
        {
            return;
        }

        editor = new() { Spacing = Tokens.Number("DvSpace2") };
        edit = new() { Rows = 3 };
        sendEdit = new() { Kind = ButtonKind.Primary, Content = ChatRows.SendEditLabel };
        cancelEdit = new() { Kind = ButtonKind.Quiet, Content = ChatRows.CancelEditLabel };
        var buttons = new FlowPanel
        {
            Gap = Tokens.Number("DvSpace2"),
            HorizontalAlignment = HorizontalAlignment.Right,
        };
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

            if ((words is not null && ReferenceEquals(at, words))
                || (reply is not null && ReferenceEquals(at, reply))
                || (unusableReply is not null && ReferenceEquals(at, unusableReply))
                || (fromGrid is not null && ReferenceEquals(at, fromGrid)))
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
