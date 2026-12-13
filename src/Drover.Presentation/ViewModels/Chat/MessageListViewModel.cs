namespace Drover.Presentation.ViewModels.Chat;

/// <summary>
/// What a conversation shows above its composer: the messages, the bot thinking, how the last reply ended, and
/// what is read out as it changes. The conversation around it sets what there is to show and calls
/// <see cref="Update"/>; the list then says what to announce and which message a link landed on.
/// </summary>
public sealed class MessageListViewModel : ObservableObject
{
    #region Private Fields

    private readonly SentenceAnnouncer announcer = new();

    private readonly ToolAnnouncer tools = new();

    private Guid? announcedFailure;

    private string? announcedUnusable;

    private Guid? shownMoment;

    private IReadOnlyList<ChatMessage>? newestOf;

    private IReadOnlySet<string>? newest;

    // A turn is shown as one, so the page never starts or ends inside one.
    private readonly ListWindow<ChatMessage> window = new(message => message.Key, message => !message.ContinuesTurn);

    private IReadOnlyList<ChatMessage>? windowOf;

    // Earlier messages asked of the server, while they are on their way.
    private Task? loadingEarlier;

    // The first message before earlier ones were asked for: once others stand before it, a step of them is shown.
    private string? earlierThan;

    // The last read of earlier messages failed: scrolling no longer reads them, only the action above the page does.
    private bool earlierStopped;

    private IReadOnlyList<ChatMessage>? announcedToolsPrefix;

    private string? announcedToolsBotName;

    private bool awayFromFoot;

    private bool newBelow;

    private string? newestBelowKey;

    private int newestBelowLength;

    private bool writingBelow;

    #endregion

    #region Properties

    /// <summary>Everything said in the conversation. What is read out, searched, and linked to is all of it.</summary>
    public IReadOnlyList<ChatMessage> Messages { get; set; } = [];

    /// <summary>
    /// The messages on the page: the newest ones, and from there wherever the reader went. A long conversation costs
    /// what its page holds; the rest of <see cref="Messages"/> is shown as the reader comes to it.
    /// </summary>
    public IReadOnlyList<ChatMessage> Shown => Window().Shown;

    /// <summary>How many messages of <see cref="Messages"/> come before the ones on the page.</summary>
    public int Earlier => Window().Earlier;

    /// <summary>
    /// True while the server holds messages before the first of <see cref="Messages"/>: the conversation is read a
    /// page at a time, and going back past what was read reads the page before it.
    /// </summary>
    public bool MoreBefore { get; set; }

    /// <summary>Messages come before the page, read or still on the server: the action above the page stands.</summary>
    public bool HasEarlier => Earlier > 0 || MoreBefore;

    /// <summary>
    /// Messages come before the page that coming near its top may bring onto it by itself: those read, and those on
    /// the server unless the last read of them failed.
    /// </summary>
    public bool CanReachEarlier => Earlier > 0 || (MoreBefore && !earlierStopped);

    /// <summary>
    /// Reads the page of the conversation before the messages read, and puts it in <see cref="Messages"/>. False when
    /// it could not be read.
    /// </summary>
    public Func<Task<bool>>? OnLoadEarlier { get; set; }

    /// <summary>How many messages come after the ones on the page. None while the page ends with the newest.</summary>
    public int Later => Window().Later;

    /// <summary>The action that stands above the page while messages come before it.</summary>
    public static string EarlierLabel => "Show earlier messages";

    public string BotName { get; set; } = string.Empty;

    public Guid BotId { get; set; }

    public int BotHue { get; set; }

    public string? BotPicture { get; set; }

    public string? BotSheetAddress { get; set; }

    public SpriteSheetBody? BotSheet { get; set; }

    /// <summary>The bot that wrote the messages a person would have, on a bot's side of work handed to it.</summary>
    public string? Asker { get; set; }

    /// <summary>True while the bot is working and has not started to answer.</summary>
    public bool Thinking { get; set; }

    /// <summary>
    /// The bot is thinking and no reply of its says so: a reply whose reasoning is arriving shows the bot thinking
    /// itself, so the list does not show it twice.
    /// </summary>
    public bool ShowsThinking => Thinking && Later == 0 && !AnyThinking();

    /// <summary>
    /// The run's work as the live edge of the list shows it, while the list shows its newest page. At rest otherwise.
    /// </summary>
    public LiveWork Live { get; private set; } = LiveWork.Rest;

    public RunView? Run { get; set; }

    public ThreadRunTiming? LastRunTiming { get; set; }

    /// <summary>Why the last reply failed and what to do, when it did.</summary>
    public string? Problem { get; set; }

    /// <summary>The run the conversation ends with, when it failed and nothing came after it.</summary>
    public RunFailure? Failure { get; set; }

    /// <summary>True while trying the failed run again is being asked for.</summary>
    public bool Retrying { get; set; }

    /// <summary>Starts a new run from the message the failed run answered.</summary>
    public Func<Task>? OnRetry { get; set; }

    /// <summary>True while a new version, or another version to show, is being asked for.</summary>
    public bool Changing { get; set; }

    /// <summary>True when the screen may add or remove reactions, and so offers the bar and pressable chips.</summary>
    public bool CanReact { get; set; } = true;

    /// <summary>Shows another version of a place in the conversation, by the id of that version.</summary>
    public Func<Guid, Task>? OnShowVersion { get; set; }

    /// <summary>Asks for another reply to the message a reply answers, by the id of the reply.</summary>
    public Func<Guid, Task>? OnRegenerate { get; set; }

    /// <summary>Sends an edit of a person's message, by its id, and has it answered.</summary>
    public Func<Guid, string, Task>? OnEdit { get; set; }

    /// <summary>Deletes a message, by its id, and with it the rest of its reply.</summary>
    public Func<Guid, Task>? OnDelete { get; set; }

    /// <summary>Forks the conversation at a message, by its id, into a new side chat.</summary>
    public Func<Guid, Task>? OnFork { get; set; }

    public Func<Guid, Guid, Task>? OnSteer { get; set; }

    /// <summary>Rewrites the words of a message in place, by its id.</summary>
    public Func<Guid, string, Task>? OnChangeText { get; set; }

    /// <summary>Toggles the person's reaction with a key on a message, by the message's id.</summary>
    public Func<Guid, string, Task>? OnReact { get; set; }

    /// <summary>Something to know about the last reply that is not a failure, such as that it was stopped.</summary>
    public string? Notice { get; set; }

    /// <summary>Reads what a finished reply's run used. Without it, replies show no usage.</summary>
    public Func<Guid, Task<RunUsageDetail>>? LoadUsage { get; set; }

    /// <summary>Where a failure to read what a reply used is written down.</summary>
    public ILogger Logger { get; set; } = Microsoft.Extensions.Logging.Abstractions.NullLogger.Instance;

    /// <summary>True while a run of the conversation is under way.</summary>
    public bool Working { get; set; }

    /// <summary>True while the run waits for the person's answer.</summary>
    public bool Waiting { get; set; }

    /// <summary>The model the conversation answers with, when it is known.</summary>
    public string? Model { get; set; }

    /// <summary>True when that model was chosen for this conversation only.</summary>
    public bool ModelIsChosen { get; set; }

    /// <summary>The one line under the composer: what the bot is doing now, and what the newest reply used.</summary>
    public ConversationStatusViewModel Status { get; } = new();

    /// <summary>Sends a person's answer to a tool call that waits for one. Returns why it failed, or nothing.</summary>
    public Func<Guid, bool, Task<string?>>? Decide { get; set; }

    /// <summary>Sends a card answer as a person’s message and returns a refusal if it could not be sent.</summary>
    public Func<CardAnswer, Task<string?>>? SendCard { get; set; }

    public Action<ChatMessage>? Reply { get; set; }

    /// <summary>Where a reply leads to the run that wrote it, as a timeline. Without it, replies lead nowhere.</summary>
    public Func<Guid, string>? RunAddress { get; set; }

    /// <summary>Removes a note the bot saved, from its card, while it still says the given text.</summary>
    public Func<Guid, string, Task<ForgetOutcome>>? Forget { get; set; }

    /// <summary>The notes forgotten from their cards, which then say so.</summary>
    public IReadOnlySet<Guid> ForgottenNotes { get; set; } = new HashSet<Guid>();

    /// <summary>The bot's memory beside the conversation, where a note that changed since its card can be seen.</summary>
    public string? MemoryHref { get; set; }

    /// <summary>The bot's Limits settings, for a person who can edit the bot; null for everyone else.</summary>
    public string? LimitsHref { get; set; }

    /// <summary>Reads a recent screenshot only when the person opens it.</summary>
    public Func<Guid, CancellationToken, Task<byte[]>>? ReadScreen { get; set; }
    /// <summary>Reads a text file's whole content for "Show all".</summary>
    public Func<SharedFile, Task<FileText>>? ReadWhole { get; set; }

    /// <summary>What a request for a person at the bot's screen needs here. Without it such a request is a plain tool card.</summary>
    public ScreenTakeovers? Takeovers { get; set; }

    /// <summary>The message the address points at, brought into view and focused once it is on the page.</summary>
    public Guid? Moment { get; set; }

    /// <summary>The group's accessible name.</summary>
    public string Name => $"Conversation with {BotName}";

    /// <summary>True until the conversation has been read: until then nothing is known to be said or not.</summary>
    public bool Loading { get; set; }

    /// <summary>
    /// Nothing was said and nothing is on its way: the bot stands there, with one line on what to do. Never while the
    /// conversation is still being read, so a conversation with messages never says it has none.
    /// </summary>
    public bool IsEmpty => !Loading && Messages.Count == 0 && !Thinking;

    /// <summary>True while the reader is far enough above the newest message that the list must not follow it.</summary>
    public bool AwayFromFoot => awayFromFoot;

    /// <summary>True when a message arrived, grew or finished while the reader stayed above the newest message.</summary>
    public bool NewBelow => newBelow;

    /// <summary>True while the bot is working below the reader's place.</summary>
    public bool WritingBelow =>
        AwayFromFoot && (Thinking || Messages is [.., { Streaming: true }]);

    /// <summary>True when the conversation can offer a useful return to its newest message.</summary>
    public bool OffersJump => !Loading && Messages.Count > 0 && AwayFromFoot;

    public static string JumpLabel => "Jump to latest";

    public static string MoreBelowLabel => "More below";

    /// <summary>The jump action's accessible name, including what changed below when there is something to say.</summary>
    public string JumpName => WritingBelow
        ? $"{JumpLabel}. {BotName} is writing below."
        : NewBelow
            ? $"{JumpLabel}. There is more below."
            : JumpLabel;

    public string StartHint => $"No messages yet. Write to {BotName} below.";

    /// <summary>What is read out, politely: the newest reply sentence by sentence, each tool call's change, a failure.</summary>
    public string? Spoken { get; private set; }

    /// <summary>The cause of the failure, as the line that ends the conversation says it.</summary>
    public FailureCause? FailureCause => Failure is { } failure ? AttentionWords.CauseOf(failure.Cause) : null;

    /// <summary>The first line of the failure card, naming the limit and its numbers when the server reported one.</summary>
    public string? FailureSentence => Failure is { } failure ? AttentionWords.Failure(failure, BotName) : null;

    /// <summary>Where the failure card's limits action goes: set for a limit stop when the person can edit the bot.</summary>
    public string? FailureLimitsHref => Failure?.Cause is FailureCauses.BudgetReached ? LimitsHref : null;

    /// <summary>The label of the failure card's limits action, or null when no limits action is offered.</summary>
    public string? FailureLimitsLabel => FailureLimitsHref is not null ? AttentionWords.OpenLimitsLabel : null;

    /// <summary>
    /// Raised to bring the newest message into view. For when the person sends: they want to see what they wrote,
    /// wherever they had scrolled to. Replies do not raise this, so reading further up is never interrupted.
    /// </summary>
    public event Action? NewestRequested;

    /// <summary>Raised after a jump so an editable conversation can put the cursor back in its message field.</summary>
    public event Action? ComposerFocusRequested;

    #endregion

    #region Public Methods

    public void ShowNewest()
    {
        SetAwayFromFoot(false);

        if (Window().ShowNewest())
        {
            OnPropertyChanged(string.Empty);
        }

        NewestRequested?.Invoke();
    }

    /// <summary>Returns to the newest message and asks an editable conversation to restore its message field.</summary>
    public void Jump()
    {
        ShowNewest();
        ComposerFocusRequested?.Invoke();
    }

    /// <summary>
    /// Records whether the reader is away from the newest message. Its named notification lets the native list
    /// refresh the overlaid jump action without redrawing every message.
    /// </summary>
    public void SetAwayFromFoot(bool away)
    {
        if (awayFromFoot == away)
        {
            return;
        }

        awayFromFoot = away;
        if (!away)
        {
            newBelow = false;
        }

        writingBelow = WritingBelow;
        OnPropertyChanged(nameof(AwayFromFoot));
    }

    /// <summary>
    /// Puts a step more of what was said before on the page, for a reader going back. When every message read is on
    /// the page and the server holds more, the page before is read first; asking again while it is on its way waits
    /// for the same read. The person asked, so a read that failed before is tried again.
    /// </summary>
    public Task ShowEarlier()
    {
        earlierStopped = false;
        return ReachEarlier();
    }

    /// <summary>
    /// <see cref="ShowEarlier"/> for a reader who scrolled near the top: after a read of earlier messages failed, it
    /// reads nothing until the person asks with the action above the page.
    /// </summary>
    public Task ReachEarlier()
    {
        if (Window().ShowEarlier())
        {
            OnPropertyChanged(string.Empty);
            return Task.CompletedTask;
        }

        if (!MoreBefore || earlierStopped || OnLoadEarlier is null)
        {
            return Task.CompletedTask;
        }

        if (loadingEarlier is { } loading)
        {
            return loading;
        }

        // A read that is over before it is kept is not kept: it is not on its way, and keeping it would answer every
        // later ask with it.
        var reading = LoadEarlier();
        if (!reading.IsCompleted)
        {
            loadingEarlier = reading;
        }

        return reading;
    }

    /// <summary>
    /// The conversation is read again from the start: a read of earlier messages that failed before no longer stops
    /// scrolling from reading them.
    /// </summary>
    public void ReadAgain() => earlierStopped = false;

    /// <summary>Puts a step more of what was said after on the page, for a reader coming forward.</summary>
    public void ShowLater()
    {
        if (Window().ShowLater())
        {
            OnPropertyChanged(string.Empty);
        }
    }

    /// <summary>Tries the failed run again. While that is being asked for, a second press does nothing.</summary>
    public Task Retry() => Retrying ? Task.CompletedTask : OnRetry?.Invoke() ?? Task.CompletedTask;

    /// <summary>Shows another version. While one change is being asked for, another does nothing.</summary>
    public Task ShowVersion(Guid messageId) => Changing ? Task.CompletedTask : OnShowVersion?.Invoke(messageId) ?? Task.CompletedTask;

    /// <summary>Asks for another reply. While one change is being asked for, another does nothing.</summary>
    public Task Regenerate(Guid replyId) => Changing ? Task.CompletedTask : OnRegenerate?.Invoke(replyId) ?? Task.CompletedTask;

    /// <summary>Sends an edit with words in it. While one change is being asked for, another does nothing.</summary>
    public Task Edit(Guid messageId, string text) =>
        Changing || string.IsNullOrWhiteSpace(text) ? Task.CompletedTask : OnEdit?.Invoke(messageId, text.Trim()) ?? Task.CompletedTask;

    /// <summary>Deletes a message. While one change is being asked for, another does nothing.</summary>
    public Task Delete(Guid messageId) => Changing ? Task.CompletedTask : OnDelete?.Invoke(messageId) ?? Task.CompletedTask;

    /// <summary>Forks the conversation at a message. While one change is being asked for, another does nothing.</summary>
    public Task Fork(Guid messageId) => Changing ? Task.CompletedTask : OnFork?.Invoke(messageId) ?? Task.CompletedTask;

    /// <summary>Rewrites a message's words in place. While one change is being asked for, another does nothing.</summary>
    public Task ChangeText(Guid messageId, string text) =>
        Changing || string.IsNullOrWhiteSpace(text) ? Task.CompletedTask : OnChangeText?.Invoke(messageId, text.Trim()) ?? Task.CompletedTask;

    /// <summary>Toggles the person's reaction with a key on a message. A reaction is never held back by another change.</summary>
    public Task React(Guid messageId, string key) => OnReact?.Invoke(messageId, key) ?? Task.CompletedTask;

    /// <summary>The id a link to a message's moment names: <c>message-</c> and the message's id.</summary>
    public static string Anchor(Guid messageId) => MessageAnchors.Anchor(messageId);

    /// <summary>
    /// The message a moment link names can take focus, so the person lands on it. The only other message that is a
    /// stop is an older reply that keeps actions out of sight (<see cref="ChatRows.RevealsActions"/>).
    /// </summary>
    public bool IsMoment(ChatMessage message) => Moment is { } moment && message.Key == moment.ToString();

    /// <summary>
    /// Where the words of a reply being written begin: the run it belongs to and the message that holds them, once
    /// any have arrived. A reader is taken to the top of it once, not carried along by its last word. Nothing while no
    /// reply is being written, and nothing for a message that only holds tool calls.
    /// </summary>
    public (string Run, string Key)? ReplyStart => Messages is [.., { FromPerson: false, Streaming: true, Text.Length: > 0 } writing]
        ? (writing.RunId?.ToString() ?? writing.Key, writing.Key)
        : null;

    /// <summary>
    /// True for a message of the newest reply (<see cref="ChatRows.NewestReply"/>), whose actions stay in view. An
    /// older reply shows its own only while asked.
    /// </summary>
    public bool IsNewestReply(ChatMessage message)
    {
        if (newest is null || !ReferenceEquals(newestOf, Messages))
        {
            (newestOf, newest) = (Messages, ChatRows.NewestReply(Messages));
        }

        return newest.Contains(message.Key);
    }

    /// <summary>
    /// Only a bot's newest message is read out, sentence by sentence. Older ones are already on the page. A tool call
    /// is read out once each time its state changes, and a failure once, when it appears.
    /// </summary>
    public void Update()
    {
        var sentences = Messages is [.., { FromPerson: false, UnusableToolRequest: false } newest]
            ? announcer.Next(newest.Key, newest.Text, newest.Streaming)
            : null;
        var changes = tools.Next(ToolsToAnnounce());
        Spoken = (sentences, changes) switch
        {
            (null, null) => Spoken,
            ({ } said, { } done) => $"{said} {done}",
            _ => sentences ?? changes,
        };

        if (Messages is [.., { FromPerson: false, UnusableToolRequest: true } unusable] && unusable.Key != announcedUnusable)
        {
            announcedUnusable = unusable.Key;
            Spoken = UnusableToolRequests.Announcement(BotName, ChatRows.OffersUnusableRetry(unusable, OnRegenerate is not null));
        }

        if (Failure is { } failure && failure.RunId != announcedFailure)
        {
            announcedFailure = failure.RunId;
            Spoken = AttentionWords.Failure(failure, BotName);
        }

        NoticeNewBelow();
        var facts = new ConversationStatusFacts(Messages, Working || Thinking, Thinking, Waiting, Model, ModelIsChosen);
        Status.Show(facts, LoadUsage, Logger);
        Live = Later == 0 ? LiveWork.Of(facts, Run, LastRunTiming) : LiveWork.Rest;
        OnPropertyChanged(string.Empty);
    }

    /// <summary>
    /// The moment to bring into view now, asked for once the list has been drawn. A moment is shown once, when its
    /// message has arrived on the page; a link followed again, after the person went elsewhere, lands again.
    /// </summary>
    public Guid? TakeMoment()
    {
        if (Moment is null)
        {
            shownMoment = null;
        }

        if (Moment is not { } moment || moment == shownMoment || !Messages.Any(message => message.Key == moment.ToString()))
        {
            return null;
        }

        shownMoment = moment;
        Window().Reach(moment.ToString());
        return moment;
    }

    #endregion

    #region Private Methods

    private void NoticeNewBelow()
    {
        var newestMessage = Messages.Count > 0 ? Messages[^1] : null;
        var key = newestMessage?.Key;
        var length = newestMessage?.Text.Length ?? 0;
        var writing = WritingBelow;

        if (AwayFromFoot
            && ((newestBelowKey is not null && (key != newestBelowKey || length != newestBelowLength))
                || (writingBelow && !writing)))
        {
            newBelow = true;
        }

        newestBelowKey = key;
        newestBelowLength = length;
        writingBelow = writing;
    }

    // The page over the messages as they are now. A conversation is worked out anew each time it changes, so the
    // page is taken again whenever the list is another one.
    private ListWindow<ChatMessage> Window()
    {
        if (!ReferenceEquals(windowOf, Messages))
        {
            windowOf = Messages;
            window.Show(Messages);
            StepIntoEarlier();
        }

        return window;
    }

    private async Task LoadEarlier()
    {
        earlierThan = Messages.Count > 0 ? Messages[0].Key : null;
        try
        {
            if (!await OnLoadEarlier!())
            {
                (earlierStopped, earlierThan) = (true, null);
            }
        }
        finally
        {
            loadingEarlier = null;
        }
    }

    // The messages read from the page before arrived in front of the page: the reader going back is shown a step of them.
    private void StepIntoEarlier()
    {
        if (earlierThan is { } first && Messages.Count > 0 && Messages[0].Key != first)
        {
            earlierThan = null;
            window.ShowEarlier();
        }
    }

    private bool AnyThinking()
    {
        for (var index = Messages.Count - 1; index >= 0; index--)
        {
            if (Messages[index].Thinking)
            {
                return true;
            }
        }

        return false;
    }

    // While a reply streams, the historical prefix of Messages is unchanged from the last update, so its already
    // announced tool cards do not need to be walked on every chunk.
    private IEnumerable<(ToolCard Card, string BotName)> ToolsToAnnounce()
    {
        if (Messages is PrefixWithTailList joined)
        {
            if (ReferenceEquals(announcedToolsPrefix, joined.Prefix) && announcedToolsBotName == BotName)
            {
                return joined.Tail.AllTools(BotName);
            }

            announcedToolsPrefix = joined.Prefix;
            announcedToolsBotName = BotName;
            return Messages.AllTools(BotName);
        }

        announcedToolsPrefix = null;
        announcedToolsBotName = null;
        return Messages.AllTools(BotName);
    }

    #endregion
}
