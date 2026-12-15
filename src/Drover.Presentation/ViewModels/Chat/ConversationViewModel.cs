namespace Drover.Presentation.ViewModels.Chat;

/// <summary>
/// One conversation with a bot, live: it loads what was said, follows the run that is answering, and sends what the
/// person writes. A bot's main conversation is opened by the bot alone; a side chat by its thread, or by nothing
/// when it is new and its first message makes it. The run itself is the server's: this only watches it and asks.
/// </summary>
public sealed class ConversationViewModel : ObservableObject, IDisposable
{
    #region Private Fields

    // Events that arrive within this long of each other are shown as one change.
    private static readonly TimeSpan catchUpWindow = TimeSpan.FromMilliseconds(60);

    private readonly DroverApi api;

    private readonly SessionState session;

    private readonly ToastService toasts;

    private readonly ShareInbox inbox;

    private readonly IUiThread ui;

    private readonly TimeProvider clock;

    private ITimer? idleTimer;

    // One drawing of the conversation waits at a time; see PendingDraw.
    private readonly PendingDraw draws;

    private readonly ILogger<ConversationViewModel> logger;

    private readonly ConversationDisplaySettings? display;

    private readonly AttachmentDraft draft = new();

    // The notes forgotten from this conversation's cards, so each card says so, and says so no longer once undone.
    private readonly HashSet<Guid> forgottenNotes = [];

    // Uploads stop when the person leaves the conversation. The token is read once, at the start, so code that
    // resumes after the conversation is gone still reads it, and never the disposed source.
    private readonly CancellationTokenSource leaving = new();

    // Remote reconciliation and local message changes replace or extend the same stored timeline. One finishes
    // before the next starts, so a late remote read cannot overwrite a message or version chosen meanwhile.
    private readonly SemaphoreSlim timelineGate = new(1, 1);

    // One card per suggestion, kept across redraws so a press updates it in place.
    private readonly Dictionary<Guid, RuleSuggestionCardViewModel> suggestionCards = [];

    private readonly Dictionary<Guid, OutreachCardViewModel> outreachCards = [];

    private ConversationParameters parameters;

    private IReadOnlyList<MessageResponse> stored = [];

    private AttachmentRules? rules;

    // The one request making this conversation's thread, while it is on its way. Sending and attaching both wait
    // for it, so a new side chat is made once however the first message and the first file race.
    private Task<ThreadSummary>? opening;

    private CancellationToken left;

    // The files of the message on its way, which leaving must not remove from under it.
    private IReadOnlyList<Guid> inFlight = [];

    private ImmutableDictionary<Guid, ToolCallView> history = [];

    // The root runs whose tool events are in the history, so a refresh asks only for the runs it has not read.
    private ImmutableHashSet<Guid> historyRuns = [];

    // The conversation is read a page at a time, newest first: true while the server holds messages before the
    // first one read.
    private bool hasEarlier;

    // The message a link last asked to be read around, so a link to one the conversation does not show is asked once.
    private Guid? soughtMoment;

    // The conversation as last worked out, and what it was worked out from, so asking again with nothing changed
    // costs nothing.
    private BuildInputs? builtFrom;

    private IReadOnlyList<ChatMessage> built = [];

    // While a run streams, the stored historical prefix does not change from chunk to chunk, so it is built once and
    // reused by reference in front of the active run's rebuilt tail.
    private StreamingPrefixCache? streamingPrefix;

    private HandoverCache? cachedHandover;

    private (Guid? HeldCallId, ScreenAccess ScreenAccess, string? ScreenSetupHref) cachedTakeoversKey;

    private ScreenTakeovers? cachedTakeovers;

    private Guid cachedRunAddressBotId;

    private Func<Guid, string>? cachedRunAddress;

    private ThreadSummary? thread;

    private RunView? run;

    private ThreadRunTiming? handedRunTiming;

    private string? reconnecting;

    private CancellationTokenSource? watch;

    private bool returnToComposer;

    private string? problem;

    private string? notice;

    // Loading until the first load has run, so the screen never says "No messages yet" about a conversation it has
    // not read. A new side chat, which has nothing to read, stops loading at once.
    private bool loading = true;

    private bool sending;

    private bool retrying;

    private bool changing;

    private bool markedOnOpen;

    private bool missing;

    // The failure of the first read, or of a later try: different from a failure after a good read, which leaves the
    // messages on screen and says what failed under them.
    private string? loadProblem;

    private bool reportedBusy;

    private Takeover? reportedTakeover;

    private ImmutableDictionary<Guid, Handoff> reportedHandoffs = [];

    private bool started;

    private bool gone;

    private long seenThreadRevision;

    private long pendingThreadRevision;

    #endregion

    #region Constants

    // How many messages one page of the conversation holds at least: the newest when it opens, and each earlier one.
    private const int PageSize = 50;

    // How many of the first messages read are tried, one after another, as the place to read again from when the one
    // before has left the conversation. Past them, the newest page is read.
    private const int PlacesToReadFrom = 3;

    #endregion

    #region Constructors

    public ConversationViewModel(
        DroverApi api,
        SessionState session,
        ToastService toasts,
        ShareInbox inbox,
        IUiThread ui,
        ILogger<ConversationViewModel> logger,
        ConversationParameters parameters,
        ConversationDisplaySettings? display = null,
        TimeProvider? time = null)
    {
        clock = time ?? TimeProvider.System;
        (this.api, this.session, this.toasts, this.inbox, this.ui, this.logger, this.parameters) = (api, session, toasts, inbox, ui, logger, parameters);
        this.display = display;
        draws = new(ui, Show);
        display?.PropertyChanged += DisplayChanged;

        Composer.RecentModels = () => session.Current is { } person && display is not null
            ? display.Recent(person.UserId, Bot.ModelConnectionId, Composer.ModelOptions)
            : [];
        seenThreadRevision = pendingThreadRevision = parameters.ThreadRevision;
        Composer.OnSend = text => Rendered(Send(text, display?.WhileWorking ?? BusySend.Queue));
        Composer.OnSteer = text => Rendered(Send(text, BusySend.Steer));
        Composer.OnQueue = text => Rendered(Send(text, BusySend.Queue));
        Composer.OnCancel = () => Rendered(Stop());
        Composer.OnFiles = files => Rendered(Attach(files));
        Composer.OnNotice = (words, kind) => toasts.Show(words, kind);
        Composer.OnRemoveFile = id => Rendered(RemoveFile(id));

        // The footer picker that is drawn today sends no effort and no web search, so a model change from it follows
        // the bot as it always has and is never refused for an effort the new model lacks.
        Composer.OnModelChosen = (model, connectionId) => Rendered(ChooseModel(new(connectionId, model, null, null)));
        Composer.OnPickerChosen = choice => Rendered(ChooseModel(choice));
        Composer.CanAddModelConnections = () => CanEditBot;
        Composer.Picker.Logger = logger;
        Composer.Picker.Notice = (words, kind) => toasts.Show(words, kind);
        Composer.Picker.SaveFavorite = (connectionId, model, favorite) => api.SetModelFavorite(SpaceId, connectionId, model, favorite);
        Composer.Picker.OnRetry = ReloadModels;
        List.OnRetry = () => Rendered(Retry());
        List.OnLoadEarlier = () => Rendered(LoadEarlier(PageSize));
        List.OnShowVersion = messageId => Rendered(ShowVersion(messageId));
        List.OnRegenerate = replyId => Rendered(Regenerate(replyId));
        List.OnEdit = (messageId, text) => Rendered(Edit(messageId, text));
        List.OnSteer = (messageId, runId) => Rendered(Steer(messageId, runId));
        List.OnDelete = messageId => Rendered(Delete(messageId));
        List.OnFork = messageId => Rendered(Fork(messageId));
        List.OnChangeText = (messageId, text) => Rendered(ChangeText(messageId, text));
        List.OnReact = (messageId, key) => Rendered(React(messageId, key));
        List.ComposerFocusRequested += () =>
        {
            if (!ReadOnly)
            {
                Composer.Focus();
            }
        };
        List.Decide = Decide;
        List.SendCard = SendCard;
        List.Reply = Reply;
        List.Forget = Forget;
        List.ReadWhole = ReadWhole;
        List.ReadScreen = (id, token) => api.GetScreenPreview(SpaceId, id, token);
        List.LoadUsage = runId => api.GetRunUsage(SpaceId, runId);
        List.Logger = logger;
        Messages = Build();
        ShowList();
        ShowComposer();
    }

    #endregion

    #region Properties

    /// <summary>The bot this conversation is with.</summary>
    public BotSummary Bot => parameters.Bot;

    /// <summary>
    /// What the bot's head shows: a failure that stands, then what the run does (Waiting while it waits for the
    /// person), then Idle once the conversation has been quiet for <see cref="BotLookState.IdleAfter"/>.
    /// </summary>
    public AvatarState LookState => Failure is not null
        ? AvatarState.Failed
        : List.Live.Edge switch
        {
            LiveEdge.Waiting => AvatarState.Waiting,
            LiveEdge.Tool => AvatarState.Tool,
            LiveEdge.Writing => AvatarState.Writing,
            LiveEdge.Thinking => AvatarState.Thinking,
            _ => UntilIdle() == TimeSpan.Zero ? AvatarState.Idle : AvatarState.Rest,
        };

    public bool Main => parameters.Main;

    public bool ReadOnly => parameters.ReadOnly;

    /// <summary>The conversation's thread once it has one: a side chat has none until its first message.</summary>
    public Guid? ThreadId => thread?.Id;

    /// <summary>The messages, the bot thinking, and how the last reply ended.</summary>
    public MessageListViewModel List { get; } = new();

    /// <summary>The field to write in. Not shown on a bot's side of work handed to it.</summary>
    public ComposerViewModel Composer { get; } = new();

    /// <summary>The side chat is not there: it was removed, or it belongs to someone else.</summary>
    public bool Missing => missing;

    /// <summary>The conversation could not be read, so what is on screen is not what was said.</summary>
    public bool LoadFailed => loadProblem is not null;

    public bool Loading => loading;

    /// <summary>
    /// True while files chosen, pasted, dropped or shared would be taken. A conversation that is only read, is not
    /// there, is still being read, could not be read, or was left takes none.
    /// </summary>
    public bool AcceptsFiles => !gone && !ReadOnly && !Missing && !loading && !LoadFailed;

    /// <summary>The new conversation's first load, and each later change of what the screen tells it, as one task to wait for.</summary>
    public Task Ready { get; private set; } = Task.CompletedTask;

    /// <summary>
    /// What is stored, then what the active run has said that is not stored yet. Each message appears once, with the
    /// tool calls it made: as the run being watched has them, or as the thread's past runs left them.
    /// </summary>
    public IReadOnlyList<ChatMessage> Messages { get; private set; } = [];

    public bool Working => run?.IsActive ?? false;

    public bool Thinking => run?.IsThinking() ?? false;

    /// <summary>True while the active run waits for a person. Nothing is happening then.</summary>
    public bool Waiting => run?.Status is "waiting";

    public string? Problem => problem;

    public string? Notice => reconnecting ?? notice ?? (ContextCleared ? ChatRows.ContextClearedNotice : null);

    /// <summary>True while the bot is given only what came after the person cleared this conversation's context.</summary>
    public bool ContextCleared => thread?.ContextFromPosition is not null;

    /// <summary>True when this conversation's context can be cleared or put back: it is open, and the person may write in it.</summary>
    public bool OffersContext => thread is not null && !ReadOnly;

    /// <summary>What the context action is called now: clearing, or putting back what was cleared.</summary>
    public string ContextLabel => ContextCleared ? ChatRows.RestoreContextLabel : ChatRows.ClearContextLabel;

    /// <summary>A bot's side of handed work was asked for by the bot above it, which wrote the task.</summary>
    public string Asker => parameters.Crew.FirstOrDefault(bot => bot.Id == Bot.ParentBotId)?.Name ?? Handover.Unknown;

    /// <summary>The conversation ends with its failed run until a run after it is under way.</summary>
    public RunFailure? Failure => Working ? null : thread?.Attention?.LastFailure;

    public bool Retrying => retrying;

    public bool Sending => sending;

    public IReadOnlySet<Guid> ForgottenNotes => forgottenNotes;

    /// <summary>The files chosen for the message being written, each with its state.</summary>
    public IReadOnlyList<AttachmentItem> Attachments => draft.Items;

    /// <summary>What a request for a person at the bot's screen needs from this conversation and the page around it.</summary>
    public ScreenTakeovers Takeovers
    {
        get
        {
            var key = (parameters.HeldCallId, parameters.ScreenAccess, parameters.ScreenSetupHref);
            if (cachedTakeovers is null || cachedTakeoversKey != key)
            {
                cachedTakeoversKey = key;
                cachedTakeovers = new(
                    key.HeldCallId,
                    key.ScreenAccess,
                    key.ScreenSetupHref,
                    OpenScreen,
                    HandBack,
                    LoadSecretInput,
                    SendSecretInput,
                    CancelSecretInput);
            }

            return cachedTakeovers;
        }
    }

    /// <summary>In place of the field to write in, on a bot's side of work handed to it.</summary>
    public string ReadHint => Working ? $"{Bot.Name} is doing this for {Asker}." : $"{Bot.Name} did this for {Asker}. It is here to read.";

    /// <summary>What is said in place of a side chat that is not there, with the way on.</summary>
    public EmptyNotice MissingNotice =>
        new("Side chat not found", "It was removed, or it belongs to someone else.", $"Back to {Bot.Name}", Addresses.Talk(Bot.Id));

    /// <summary>What stands in for a conversation that could not be read, with the way to try again.</summary>
    public EmptyNotice LoadFailedNotice =>
        new("DroverHand could not load this conversation", loadProblem!, "Try again", null);

    /// <summary>Said, politely, while the conversation is read.</summary>
    public static string LoadingHint => "Loading the conversation.";

    /// <summary>Why the message field is disabled while the conversation could not be read.</summary>
    public static string FieldUnavailableHint => "Available when the conversation has loaded.";

    /// <summary>A new side chat got its thread from its first message.</summary>
    public Func<ThreadSummary, Task>? OnThreadStarted { get; set; }

    /// <summary>The person forked this conversation at a message into a new side chat.</summary>
    public Func<ThreadSummary, Task>? OnForked { get; set; }

    /// <summary>The thread's title, activity, or working run changed.</summary>
    public Func<ThreadSummary, Task>? OnThreadChanged { get; set; }

    /// <summary>The bot started or stopped working here. Waiting for a person's answer is not working.</summary>
    public Func<bool, Task>? OnBusyChanged { get; set; }

    /// <summary>The work this conversation's run has handed to other bots changed, by the bot that has it.</summary>
    public Func<IReadOnlyDictionary<Guid, Handoff>, Task>? OnHandoffsChanged { get; set; }

    /// <summary>The person took over the bot's screen for this request: the screen opens beside the conversation.</summary>
    public Func<Takeover, Task>? OnOpenScreen { get; set; }

    /// <summary>The request for the person at the bot's screen that waits here changed, or none waits any more.</summary>
    public Func<Takeover?, Task>? OnTakeoverChanged { get; set; }

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    private bool Busy => Working && run?.Status is not "waiting";

    // The first message read; the conversation is read again from there. An id, never a position: deleting a
    // message moves every message after it up a place, and an id still names the same message.
    private Guid? OldestId => stored.FirstOrDefault(message => message.Position is not null)?.Id;

    private bool CanEditBot => session.Space?.Role is "owner" or "admin";

    // Who reads what a reply used, by the same rule the server answers with.
    private UsageReader? Reader => session.Current is { } person
        ? new UsageReader(person.UserId, CanEditBot)
        : null;

    #endregion

    #region Public Methods

    public void Dispose()
    {
        if (gone)
        {
            return;
        }

        gone = true;
        display?.PropertyChanged -= DisplayChanged;

        Composer.TakesFiles = false;
        watch?.Cancel();
        watch?.Dispose();
        leaving.Cancel();
        leaving.Dispose();
        idleTimer?.Dispose();
        RemoveUnsentFiles();
    }

    /// <summary>
    /// The screen around the conversation changed, or shows it for the first time. The first call loads the
    /// conversation; each one after it only takes in what changed.
    /// </summary>
    public Task SetParameters(ConversationParameters changed)
    {
        parameters = changed;
        return Ready = Rendered(started ? ParametersSet() : StartThenParametersSet());
    }

    /// <summary>Reads a conversation that could not be read again. A second press while one is running does nothing.</summary>
    public Task Reload()
    {
        if (!LoadFailed || loading)
        {
            return Ready;
        }

        loadProblem = null;
        return Ready = ReadAgain();
    }

    /// <summary>
    /// Makes this conversation's thread when a call needs it before a message or file does. A refusal is shown in
    /// the conversation and leaves the call unopened.
    /// </summary>
    public async Task<Guid?> OpenForCall()
    {
        if (ReadOnly || loading || missing || LoadFailed || gone)
        {
            return null;
        }

        problem = null;
        try
        {
            return (await OpenThread()).Id;
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped opening a call for thread {ThreadId}", thread?.Id);
            problem = "The call was not started. This conversation is no longer open.";
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A conversation could not be opened for a call in the {Screen}", nameof(ConversationViewModel));
            problem = $"The call was not started. {Failures.Sentence(exception, "Check that the server is running.")}";
        }

        Changed();
        return null;
    }

    #endregion

    #region Loading

    private async Task ReadAgain()
    {
        var revision = pendingThreadRevision;
        await Rendered(Start());
        if (!LoadFailed)
        {
            seenThreadRevision = Math.Max(seenThreadRevision, revision);
        }

        await ParametersSet();
    }

    private async Task StartThenParametersSet()
    {
        started = true;
        await Rendered(Start());
        await ParametersSet();
    }

    private async Task Start()
    {
        left = leaving.Token;

        // A try starts from nothing: what an earlier read left must not appear beside what this one reads.
        loadProblem = null;
        stored = [];
        history = [];
        historyRuns = [];
        hasEarlier = false;
        soughtMoment = null;
        thread = null;
        List.ReadAgain();
        Composer.OpenConversation();

        // A new conversation has handed nothing out yet; the one shown before may have.
        if (!ReadOnly)
        {
            await Tell<IReadOnlyDictionary<Guid, Handoff>>(OnHandoffsChanged, reportedHandoffs);
        }

        if (!Main && parameters.ThreadId is null)
        {
            loading = false;
            return;
        }

        loading = true;
        Task<MessagePageResponse>? speculativePage = null;
        Task<ConversationModelChoice?>? speculativeModels = null;
        try
        {
            var known = !ReadOnly
                && parameters.KnownThread is { } candidate
                && candidate.BotId == Bot.Id
                && (Main ? candidate.IsMain : candidate.Id == parameters.ThreadId)
                    ? candidate
                    : null;

            var openingThread = Main ? api.OpenMainThread(SpaceId, Bot.Id) : api.GetThread(SpaceId, parameters.ThreadId!.Value);
            if (known is not null)
            {
                // The thread id is already known from the crew list, so read the newest message page and available
                // models in parallel with opening the thread instead of waiting a full round-trip first. Tool history
                // waits for the authoritative active run id returned by opening the thread.
                speculativePage = api.ListMessagePage(SpaceId, known.Id, null, PageSize);
                speculativeModels = LoadModels(known.Id);
            }

            thread = await openingThread;
            if (thread.BotId != Bot.Id)
            {
                ObserveFaults(speculativePage, speculativeModels);
                (thread, missing) = (null, true);
                return;
            }

            // A bot's side of handed work is one task and what was done for it, so it is read whole.
            if (ReadOnly)
            {
                ObserveFaults(speculativePage, speculativeModels);
                stored = await api.ListMessages(SpaceId, thread.Id);
                await FollowHandedWork(thread.Id);
                return;
            }

            Task<MessagePageResponse> pageTask;
            Task<ConversationModelChoice?> models;
            if (known is not null && known.Id == thread.Id)
            {
                pageTask = speculativePage!;
                models = speculativeModels!;
                speculativePage = null;
                speculativeModels = null;
            }
            else
            {
                ObserveFaults(speculativePage, speculativeModels);
                speculativePage = null;
                speculativeModels = null;
                pageTask = api.ListMessagePage(SpaceId, thread.Id, null, PageSize);
                models = LoadModels(thread.Id);
            }

            // Show the conversation as soon as its messages and tool history arrive; model choices fill in once ready
            // without holding back the first render of what was said.
            var page = await pageTask;
            var toolHistory = await ReadToolHistory(thread.Id, RunsToRead(page.Messages, null), thread.ActiveRunId, default);
            Take(new PageRead(page, toolHistory));

            if (!Main)
            {
                await Tell(OnThreadChanged, thread);
            }

            ResumeActiveRun(thread);
            await ReportBusy();
            var shownAndSeen = ShownThenMarkSeen();
            var loadedModels = await models;
            Composer.ShowModels(loadedModels);
            Changed();
            await shownAndSeen;
        }
        catch (DroverApiException exception) when (!Main && exception.StatusCode is HttpStatusCode.NotFound)
        {
            ObserveFaults(speculativePage, speculativeModels);
            logger.LogInformation(exception, "Thread {ThreadId} was not found", parameters.ThreadId);
            missing = true;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            ObserveFaults(speculativePage, speculativeModels);
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            loadProblem = Failures.Sentence(exception);
        }
        finally
        {
            loading = false;
        }
    }

    private void ObserveFaults(params Task?[] tasks)
    {
        foreach (var task in tasks)
        {
            if (task is not null)
            {
                _ = ObserveFault(task);
            }
        }
    }

    private async Task ObserveFault(Task task)
    {
        try
        {
            await task;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogDebug(exception, "Discarded a speculative conversation read in the {Screen}", nameof(ConversationViewModel));
        }
    }

    // The conversation is on screen as soon as it is read; telling the server it was seen does not hold it back.
    private async Task ShownThenMarkSeen()
    {
        markedOnOpen = parameters.Opened;
        loading = false;
        Changed();
        await MarkSeen();
    }

    // The start page's conversation becomes seen when the person chooses its bot: the conversation stays, the address changes.
    private async Task ParametersSet()
    {
        pendingThreadRevision = Math.Max(pendingThreadRevision, parameters.ThreadRevision);
        if (parameters.Opened && !markedOnOpen && thread is not null && !loading)
        {
            markedOnOpen = true;
            await MarkSeen();
        }

        await TakeReportedChanges();
        await ReachMoment();
    }

    // A signal says to fetch again, never what changed. Revisions coalesce repeated signals while one read is in
    // flight. The timeline gate makes this read atomic with sends and version changes, and a later revision loops.
    private async Task TakeReportedChanges()
    {
        while (CanTakeReportedChanges() && pendingThreadRevision > seenThreadRevision)
        {
            var revision = pendingThreadRevision;
            try
            {
                await timelineGate.WaitAsync(left);
            }
            catch (OperationCanceledException) when (left.IsCancellationRequested)
            {
                logger.LogDebug("Stopped waiting to read a change to thread {ThreadId}", thread?.Id);
                return;
            }

            try
            {
                if (!CanTakeReportedChanges() || revision <= seenThreadRevision)
                {
                    continue;
                }

                var latest = await api.GetThread(SpaceId, thread!.Id, left);
                Take(await ReadLoaded(latest.Id, latest.ActiveRunId, null, left));
                (thread, seenThreadRevision) = (latest, revision);
                ClearSupersededRun();

                if (latest.ActiveRunId is { } runId && run?.RunId != runId)
                {
                    Watch(runId);
                }

                await ReportBusy();
                Changed();
                await MarkSeen();
            }
            catch (OperationCanceledException) when (left.IsCancellationRequested)
            {
                logger.LogDebug("Stopped taking in a change to thread {ThreadId}", thread?.Id);
                return;
            }
            catch (Exception exception) when (Failures.IsReportable(exception))
            {
                logger.LogWarning(
                    exception,
                    "A change to thread {ThreadId} could not be read in the {Screen}",
                    thread?.Id,
                    nameof(ConversationViewModel));
                return;
            }
            finally
            {
                timelineGate.Release();
            }
        }
    }

    private void ClearSupersededRun()
    {
        if (run is { IsActive: false } previous
            && previous.Messages.Any(message => !stored.Any(item => item.Id == message.Id)))
        {
            StopWatching();
            (run, notice) = (null, null);
        }
    }

    private bool CanTakeReportedChanges() =>
        thread is not null && !ReadOnly && !loading && !LoadFailed && !missing && !gone && !sending && !retrying
        && !changing && run is not { IsActive: true };

    // Past tool calls are shown as their runs' logs left them. Without the log the conversation still reads: each call
    // is then shown as the stored messages tell it. Handed work is one run and its log is read whole.
    private async Task<ImmutableDictionary<Guid, ToolCallView>> LoadWholeToolHistory(Guid threadId, Guid? activeRunId, CancellationToken cancellationToken = default)
    {
        try
        {
            return ToolHistory.From(await api.ListToolEvents(SpaceId, threadId, cancellationToken), activeRunId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The tool history of thread {ThreadId} could not be loaded", threadId);
            return [];
        }
    }

    // The tool calls of the runs named, as their logs left them, and the runs read. A run still working is watched,
    // so its calls are left to its own view, and it is read again once it has ended.
    private async Task<ToolHistoryPiece> ReadToolHistory(
        Guid threadId,
        List<Guid> runIds,
        Guid? activeRunId,
        CancellationToken cancellationToken)
    {
        List<Guid> ended = [.. runIds.Where(runId => runId != activeRunId)];
        if (ended.Count == 0)
        {
            return new([], []);
        }

        try
        {
            List<RunEventResponse> events = [];
            foreach (var some in ended.Chunk(ConversationPages.MostToolEventRuns))
            {
                events.AddRange(await api.ListToolEvents(SpaceId, threadId, some, cancellationToken));
            }

            return new(ToolHistory.From(events, activeRunId), [.. ended]);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The tool history of thread {ThreadId} could not be loaded", threadId);
            return new([], []);
        }
    }

    // The runs of these messages whose logs have not been read, and the run that has just ended.
    private List<Guid> RunsToRead(IReadOnlyList<MessageResponse> messages, Guid? ended)
    {
        List<Guid> runIds = [.. messages.Select(message => message.RunId).OfType<Guid>().Distinct().Where(runId => !historyRuns.Contains(runId))];
        if (ended is { } endedId && !runIds.Contains(endedId))
        {
            runIds.Add(endedId);
        }

        return runIds;
    }

    // What has been read of the conversation, again: from its first message on, so a change anywhere in it is seen
    // and what came after is added, with the tool calls of runs not read yet and of the run that just ended.
    private async Task<PageRead> ReadLoaded(Guid threadId, Guid? activeRunId, Guid? ended, CancellationToken cancellationToken)
    {
        var page = await ReadLoadedMessages(threadId, cancellationToken);
        return new(page, await ReadToolHistory(threadId, RunsToRead(page.Messages, ended), activeRunId, cancellationToken));
    }

    // When the first message read has left the conversation since (deleted, edited, or in a version moved away
    // from), it is read again from the next message read, so the reader keeps their place. Only when none of the
    // first few is still there is the newest page read.
    private async Task<MessagePageResponse> ReadLoadedMessages(Guid threadId, CancellationToken cancellationToken = default)
    {
        foreach (var place in stored.Where(message => message.Position is not null).Take(PlacesToReadFrom).Select(message => message.Id))
        {
            try
            {
                return await api.ListMessagesFrom(SpaceId, threadId, place, cancellationToken);
            }
            catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.NotFound)
            {
                logger.LogInformation(exception, "Message {MessageId} has left thread {ThreadId}; reading from the next one", place, threadId);
            }
        }

        return await api.ListMessagePage(SpaceId, threadId, null, PageSize, cancellationToken);
    }

    // What was read takes the place of what had been read; the tool calls read are added to those already known.
    private void Take(PageRead read)
    {
        (stored, hasEarlier) = (read.Page.Messages, read.Page.HasEarlier);
        Take(read.History);
    }

    private void Take(ToolHistoryPiece piece)
    {
        history = history.SetItems(piece.Calls);
        historyRuns = historyRuns.Union(piece.Runs);
    }

    // The page before the first message read, put in front of it. False when nothing more was read.
    private async Task<bool> LoadEarlier(int limit)
    {
        try
        {
            await timelineGate.WaitAsync(left);
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped waiting to read earlier messages of thread {ThreadId}", thread?.Id);
            return false;
        }

        try
        {
            if (thread is not { } shown || !hasEarlier || gone || OldestId is null)
            {
                return false;
            }

            var page = await ReadPageBefore(shown, limit);
            var tools = await ReadToolHistory(shown.Id, RunsToRead(page.Messages, null), shown.ActiveRunId, left);
            var had = stored.Count;
            (stored, hasEarlier) = (Joined(page.Messages, stored), page.HasEarlier);
            Take(tools);
            return stored.Count > had;
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped reading earlier messages of thread {ThreadId}", thread?.Id);
            return false;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "Earlier messages of thread {ThreadId} could not be read", thread?.Id);
            toasts.Show($"Earlier messages could not be loaded. {Failures.Sentence(exception, "Check that the server is running.")}", ToastKind.Error);
            return false;
        }
        finally
        {
            timelineGate.Release();
        }
    }

    // The page before the first message read. When that message has left the conversation since, what was read is
    // read again first, so the page before is asked of a message still in it.
    private async Task<MessagePageResponse> ReadPageBefore(ThreadSummary shown, int limit)
    {
        try
        {
            return await api.ListMessagePage(SpaceId, shown.Id, OldestId, limit, left);
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.NotFound)
        {
            logger.LogInformation(exception, "The first message read of thread {ThreadId} has left it; reading it again", shown.Id);
            Take(await ReadLoaded(shown.Id, shown.ActiveRunId, null, left));
            return hasEarlier && OldestId is { } oldest
                ? await api.ListMessagePage(SpaceId, shown.Id, oldest, limit, left)
                : new([], hasEarlier);
        }
    }

    // Earlier messages put in front of later ones. A message in both is kept once, as the later read has it.
    private static IReadOnlyList<MessageResponse> Joined(IReadOnlyList<MessageResponse> earlier, IReadOnlyList<MessageResponse> later)
    {
        var laterIds = later.Select(message => message.Id).ToHashSet();
        return [.. earlier.Where(message => !laterIds.Contains(message.Id)), .. later];
    }

    // A link to a message the pages read so far do not hold reads the conversation from the turn it stands in on, in
    // one request. Each link is asked once: a message the conversation does not show is not asked for again.
    private async Task ReachMoment()
    {
        if (parameters.Moment is not { } moment || moment == soughtMoment || ReadOnly || thread is null
            || stored.Any(message => message.Id == moment))
        {
            return;
        }

        soughtMoment = moment;
        try
        {
            await timelineGate.WaitAsync(left);
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped waiting to read around a message of thread {ThreadId}", thread?.Id);
            return;
        }

        try
        {
            if (thread is not { } shown || gone || stored.Any(message => message.Id == moment))
            {
                return;
            }

            var page = await api.ListMessagesAround(SpaceId, shown.Id, moment, left);
            var tools = await ReadToolHistory(shown.Id, RunsToRead(page.Messages, null), shown.ActiveRunId, left);
            (stored, hasEarlier) = Reached(page);
            Take(tools);
            Changed();
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.NotFound)
        {
            logger.LogInformation(exception, "Message {MessageId} is not in the conversation thread {ThreadId} shows", moment, thread?.Id);
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped reading around a message of thread {ThreadId}", thread?.Id);
            soughtMoment = null;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            // Only a message the conversation does not show is not asked for again; a failed read may be tried again.
            soughtMoment = null;
            logger.LogWarning(exception, "The messages around {MessageId} in thread {ThreadId} could not be read", moment, thread?.Id);
            toasts.Show($"The linked message could not be loaded. {Failures.Sentence(exception, "Check that the server is running.")}", ToastKind.Error);
        }
        finally
        {
            timelineGate.Release();
        }
    }

    // The conversation read from a linked message's turn on, which runs to its end, joined to what was read so it
    // stays one stretch without a gap: what was read before the page stays in front of it.
    private (IReadOnlyList<MessageResponse> Stored, bool HasEarlier) Reached(MessagePageResponse page)
    {
        var ids = page.Messages.Select(message => message.Id).ToHashSet();
        List<MessageResponse> before = [.. stored.TakeWhile(message => !ids.Contains(message.Id))];
        return before.Count == 0 || before.Count == stored.Count
            ? (page.Messages, page.HasEarlier)
            : ([.. before, .. page.Messages], hasEarlier);
    }

    // Choosing a model is a quiet option: when what it may choose cannot be read, the conversation reads and answers
    // as before, with the bot's own model, and offers no choice.
    private async Task<ConversationModelChoice?> LoadModels(Guid threadId)
    {
        try
        {
            return await api.GetConversationModelsAcrossConnections(SpaceId, threadId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The models of thread {ThreadId} could not be read", threadId);
            return null;
        }
    }

    // The server decides whether the bot may answer with the model and its options. A refusal says why, and the
    // choice goes back. The whole wanted state goes together, so nothing is left to what was stored before.
    private async Task ChooseModel(ModelPickerChoice choice)
    {
        if (thread is not { } shown)
        {
            return;
        }

        try
        {
            ChooseModelRequest request = new(choice.Model, choice.ConnectionId, choice.ReasoningEffort, choice.WebSearch);
            var chosen = await api.ChooseConversationModelAcrossConnections(SpaceId, shown.Id, request);
            Composer.ShowModels(chosen);
            if (session.Current is { } person && choice.Model is not null
                && chosen.Chosen == choice.Model && chosen.ChosenConnectionId == choice.ConnectionId)
            {
                display?.Remember(person.UserId, choice.ConnectionId ?? Bot.ModelConnectionId, choice.Model);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The model of thread {ThreadId} could not be chosen", shown.Id);
            toasts.Show(Failures.Sentence(exception, "Check that the server is running."), ToastKind.Error);
            Composer.ShowModels(await LoadModels(shown.Id));
        }
    }

    // The picker's Try again: the models are read once more, with the picker saying it is loading meanwhile.
    private async Task ReloadModels()
    {
        if (thread is not { } shown)
        {
            return;
        }

        Composer.Picker.ShowLoading();
        Composer.ShowModels(await LoadModels(shown.Id));
    }

    // A reply that was under way when the conversation loaded is picked up again: its events are read from the first,
    // so the text that had already arrived is rebuilt and the rest follows.
    private void ResumeActiveRun(ThreadSummary shown)
    {
        if (shown.ActiveRunId is { } runId)
        {
            Watch(runId);
        }
    }

    #endregion

    #region Sending

    // Starting a side chat changes the address, and the shell then moves focus to the screen. The person is in the
    // middle of a conversation, so the cursor goes back to the message field once that has happened.
    private async Task AfterShown()
    {
        if (returnToComposer && !missing && !ReadOnly)
        {
            returnToComposer = false;
            Composer.Focus();
        }

        await TakeWhatWasShared();
    }

    // What another app shared, once the person has chosen this bot for it, becomes this conversation's draft: the
    // words in the field, the files uploaded as any chosen file is. Sending stays the person's own act. A conversation
    // that takes no files now (it could not be read, say) leaves the share waiting for the next time it is opened.
    private async Task TakeWhatWasShared()
    {
        if (!Main || !AcceptsFiles || inbox.TakeFor(Bot.Id) is not { } shared)
        {
            return;
        }

        if (shared.Text.Length > 0)
        {
            Composer.Write(shared.Text);
        }

        if (shared.Files.Count > 0)
        {
            await Attach(shared.Files);
        }

        Changed();
    }

    private void Reply(ChatMessage source)
    {
        if (ReadOnly || !source.MayReply)
        {
            return;
        }

        var author = source.FromPerson ? source.Owned ? "You" : source.SentBy ?? "Person" : Bot.Name;
        var words = source.Text;
        if (string.IsNullOrWhiteSpace(words))
        {
            words = source.Files.Count > 0 ? source.Files[0].Name : string.Empty;
        }

        Composer.Reply(new(author, QuoteExcerpt.Of(words), null, source.Key, true));
        Changed();
    }

    private async Task<bool> Send(string text, BusySend mode) => await PostMessage(text, null, mode) is null;

    private async Task Steer(Guid messageId, Guid runId)
    {
        if (ReadOnly || run is not { IsActive: true } || run.RunId != runId
            || !Messages.Any(message => message.CanSteer && message.SteerableRunId == runId && ChatRows.StoredId(message) == messageId))
        {
            return;
        }

        await Change(current => api.SteerMessage(SpaceId, current.Id, messageId, runId, left),
            "Could not steer this run.",
            apply: promoted => stored = [.. stored.Select(message => message.Id == promoted.Id && message.Position is null
                ? message with { Steers = promoted.Steers }
                : message)]);
    }

    private Task<string?> SendCard(CardAnswer answer) => ReadOnly || thread is null || sending
        ? Task.FromResult<string?>("Wait until this conversation is ready, then try again.")
        : PostMessage(null, answer);

    private async Task<string?> PostMessage(string? text, CardAnswer? answer, BusySend mode = BusySend.Queue)
    {
        var quote = answer is null ? Composer.Quote : null;
        sending = true;
        (problem, notice) = (null, null);
        string? refusal = null;
        var enteredTimeline = false;
        try
        {
            await timelineGate.WaitAsync(left);
            enteredTimeline = true;
            thread = await OpenThread();
            var fileIds = inFlight = answer is null ? draft.FileIds : [];
            var sent = answer is null
                ? await api.SendMessage(SpaceId, thread.Id, text!,
                    mode is BusySend.Steer ? BusyModes.Steer : BusyModes.Queue, fileIds: fileIds,
                    quote: quote?.MessageKey is { } key && Guid.TryParse(key, out var source)
                        ? new QuoteRequest(thread.Id, source) : null)
                : await api.SendMessage(SpaceId, thread.Id, answer);

            // Only the files that went: one attached while the message was on its way stays for the next.
            draft.Sent(fileIds);
            stored = [.. stored, sent.Message];
            var title = thread.Title ?? (thread.IsMain || string.IsNullOrEmpty(text) ? null : text);
            thread = thread with { Title = title, ActiveRunId = sent.Run.Id };
            await ThreadChanged(thread);
            if (run is not { IsActive: true } || run.RunId != sent.Run.Id)
            {
                Watch(sent.Run.Id);
            }

            await ReportBusy();

            ShowNewest();
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped sending to thread {ThreadId}", thread?.Id);
            refusal = "This conversation is no longer open.";
        }
        catch (DroverApiException exception) when (answer is not null && exception.StatusCode is HttpStatusCode.Conflict)
        {
            logger.LogInformation(exception, "Card {ToolCallId} changed before its answer was sent", answer.ToolCallId);
            refusal = Failures.Sentence(exception);
            if (thread is { } current)
            {
                await ReadCardAnswer(current.Id);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            refusal = Failures.Sentence(exception);
            if (answer is null)
            {
                problem = $"Your message was not sent. {refusal} It is back in the message field.";
            }
        }
        finally
        {
            if (enteredTimeline)
            {
                timelineGate.Release();
            }

            sending = false;
            inFlight = [];
            Changed();
        }

        await TakeReportedChanges();
        return refusal;
    }

    // A second device may have answered before its notification reached this conversation.
    private async Task ReadCardAnswer(Guid threadId)
    {
        try
        {
            var page = await ReadLoadedMessages(threadId, left);
            (stored, hasEarlier) = (page.Messages, page.HasEarlier);
            Changed();
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped reading the answer to a card in thread {ThreadId}", threadId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The answer to a card in thread {ThreadId} could not be read", threadId);
        }
    }

    // The first message of a new side chat makes its thread, and the address follows.
    private async Task<ThreadSummary> StartSideChat()
    {
        var made = await api.CreateThread(SpaceId, Bot.Id, cancellationToken: left);
        returnToComposer = true;
        await Tell(OnThreadStarted, made);
        return made;
    }

    // The list shows the new message first, then scrolls to it.
    private void ShowNewest()
    {
        Changed();
        if (!missing && !loading)
        {
            ui.Post(List.ShowNewest);
        }
    }

    private async Task Stop()
    {
        if (run is null)
        {
            return;
        }

        try
        {
            await api.CancelRun(SpaceId, run.RunId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            problem = $"The reply was not stopped. {Failures.Sentence(exception, "Check that the server is running.")}";
        }
    }

    // The takeover is recorded before the screen opens beside the conversation, so the audit log has it.
    private async Task<string?> OpenScreen(Takeover takeover)
    {
        var refused = await api.TakeOver(SpaceId, takeover.ToolCallId, logger);

        if (refused is null)
        {
            await Tell(OnOpenScreen, takeover);
        }

        return refused;
    }

    private Task<string?> HandBack(Guid toolCallId, bool done, string? note) => api.HandBack(SpaceId, toolCallId, done, note, logger);

    private Task<SecretInputCard> LoadSecretInput(Guid botId, Guid toolCallId) =>
        api.GetBotSandboxSecretInput(SpaceId, botId, toolCallId);

    private async Task<string?> SendSecretInput(Guid botId, Guid toolCallId, string value, int x, int y)
    {
        try
        {
            await api.SendBotSandboxSecretInput(
                SpaceId,
                botId,
                new SecretInputRequest(toolCallId, value, x, y));
            return null;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(
                exception,
                "A secret input request failed in the {Screen}",
                nameof(ConversationViewModel));
            return Failures.Sentence(exception);
        }
    }

    private Task<string?> CancelSecretInput(Guid toolCallId) => Decide(toolCallId, approved: false);

    // A person's answer to a tool call that waits for one. The run's log then shows what happened.
    private async Task<string?> Decide(Guid toolCallId, bool approved)
    {
        try
        {
            await api.DecideToolCall(SpaceId, toolCallId, approved);
            return null;
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.Conflict)
        {
            logger.LogInformation(exception, "Tool call {ToolCallId} was answered already", toolCallId);
            return "This request was answered already.";
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            return $"Your answer was not sent. {Failures.Sentence(exception, "Check that the server is running.")}";
        }
    }

    // "Forget" on a note the bot saved in this conversation removes the note while it still says what the card shows;
    // the card then says so, and a toast offers Undo as the memory panel does.
    private async Task<ForgetOutcome> Forget(Guid noteId, string text)
    {
        try
        {
            var receipt = await api.ForgetMemoryNote(SpaceId, Bot.Id, noteId, text);
            Forgotten(noteId, true);
            toasts.Show(
                MemoryWords.Removed(text),
                ToastKind.Info,
                new ToastAction("Undo", () => Restore(noteId, receipt.Undo), MemoryWords.UndoRemoving(text), receipt.UndoUntil));
            return new(true);
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.NotFound)
        {
            // Removed already, in the panel or by the bot: what the person asked for is so, and the card says it.
            logger.LogInformation(exception, "Note {NoteId} was gone before it was forgotten", noteId);
            Forgotten(noteId, true);
            return new(true);
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.Conflict)
        {
            logger.LogInformation(exception, "Note {NoteId} changed after its card was drawn", noteId);
            return new(false, Changed: true);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            return new(false, Problem: $"The note was not forgotten. {Failures.Sentence(exception, "Check that the server is running.")}");
        }
    }

    private async Task Restore(Guid noteId, string undo)
    {
        try
        {
            await api.RestoreMemoryNote(SpaceId, Bot.Id, undo);
            ui.Post(() => Forgotten(noteId, false));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            toasts.Show(exception is DroverApiException { StatusCode: HttpStatusCode.NotFound } ? MemoryWords.Gone : Failures.Sentence(exception, "Check that the server is running."), ToastKind.Error);
        }
    }

    private void Forgotten(Guid noteId, bool forgotten)
    {
        if (forgotten ? forgottenNotes.Add(noteId) : forgottenNotes.Remove(noteId))
        {
            Changed();
        }
    }

    // The failed run's message is answered again by a new run, which is followed like any other.
    private async Task Retry()
    {
        if (retrying || thread?.Attention?.LastFailure is not { } failure)
        {
            return;
        }

        retrying = true;
        (problem, notice) = (null, null);
        var enteredTimeline = false;
        try
        {
            await timelineGate.WaitAsync(left);
            enteredTimeline = true;
            var next = await api.RetryRun(SpaceId, failure.RunId);
            thread = thread with { ActiveRunId = next.Id, Attention = thread.Attention with { Failed = false, LastFailure = null } };
            await ThreadChanged(thread);
            Watch(next.Id);
            await ReportBusy();

            // The line and its button are gone; Stop, in the composer, took their place.
            returnToComposer = true;
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped retrying thread {ThreadId}", thread?.Id);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            problem = $"It was not tried again. {Failures.Sentence(exception, "Check that the server is running.")}";
        }
        finally
        {
            if (enteredTimeline)
            {
                timelineGate.Release();
            }

            retrying = false;
        }

        await TakeReportedChanges();
    }

    #endregion

    #region Versions

    private Task Regenerate(Guid replyId) =>
        StartVersion(thread => api.RegenerateReply(SpaceId, thread.Id, replyId), "No other reply was asked for.");

    private Task Edit(Guid messageId, string text) =>
        StartVersion(thread => api.EditMessage(SpaceId, thread.Id, messageId, text), "Your edit was not sent.");

    // A new version is answered by a new run, which is followed like any other. The version left is kept on the
    // server, so the conversation is read again to show the one that is now shown.
    private async Task StartVersion(Func<ThreadSummary, Task<SendMessageResponse>> ask, string notDone)
    {
        if (changing || thread is null)
        {
            return;
        }

        changing = true;
        (problem, notice) = (null, null);
        var enteredTimeline = false;
        try
        {
            await timelineGate.WaitAsync(left);
            enteredTimeline = true;
            var started = await ask(thread);
            var page = await ReadLoadedMessages(thread.Id);
            (stored, hasEarlier) = (page.Messages, page.HasEarlier);
            thread = thread with
            {
                ActiveRunId = started.Run.Id,
                Attention = thread.Attention is { } attention ? attention with { Failed = false, LastFailure = null } : null,
            };
            await ThreadChanged(thread);
            Watch(started.Run.Id);
            await ReportBusy();
            ShowNewest();
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped changing thread {ThreadId}", thread?.Id);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            problem = $"{notDone} {Failures.Sentence(exception, "Check that the server is running.")}";
        }
        finally
        {
            if (enteredTimeline)
            {
                timelineGate.Release();
            }

            changing = false;
        }

        await TakeReportedChanges();
    }

    // A deleted message leaves the conversation, which is read again; a toast offers to put it back for a while.
    private async Task Delete(Guid messageId)
    {
        var fromPerson = Messages.FirstOrDefault(message => message.Key == messageId.ToString())?.FromPerson ?? true;
        var deleted = await Change(
            current => api.DeleteMessage(SpaceId, current.Id, messageId),
            "The message was not deleted.");

        if (deleted is null)
        {
            return;
        }

        toasts.Show(
            fromPerson ? ChatRows.MessageDeleted : ChatRows.ReplyDeleted,
            ToastKind.Info,
            deleted.UndoUntil is { } until
                ? new ToastAction(ChatRows.UndoLabel, () => Rendered(PutBack(messageId)), $"{ChatRows.UndoLabel}: {(fromPerson ? ChatRows.MessageDeleted : ChatRows.ReplyDeleted).ToLowerInvariant()}", until)
                : null);
    }

    /// <summary>
    /// Clears this conversation's context, or puts it back when it was cleared. The messages stay; only what the bot is
    /// given changes, so a conversation a provider refuses to read can go on.
    /// </summary>
    public Task ChangeContext() => Rendered(SetContext());

    private async Task SetContext()
    {
        var clearing = !ContextCleared;
        var changed = await Change(
            current => clearing ? api.ClearConversationContext(SpaceId, current.Id) : api.RestoreConversationContext(SpaceId, current.Id),
            clearing ? ChatRows.ContextNotCleared : ChatRows.ContextNotRestored,
            apply: updated => thread = updated);

        if (changed is not null)
        {
            toasts.Show(clearing ? ChatRows.ContextCleared : ChatRows.ContextRestored, ToastKind.Success);
        }
    }

    // The fork is a new side chat; this conversation stays as it is, so nothing here is read again.
    private async Task Fork(Guid messageId)
    {
        var made = await Change(
            current => api.ForkConversation(SpaceId, current.Id, messageId),
            ChatRows.NotForked,
            apply: _ => { });

        if (made is not null && OnForked is { } forked)
        {
            await forked(made);
        }
    }

    private async Task PutBack(Guid messageId) =>
        await Change<object?>(
            async current =>
            {
                await api.RestoreMessage(SpaceId, current.Id, messageId);
                return null;
            },
            "It could not be put back.",
            ok: true);

    // The words of a message are rewritten in place; a toast offers to put the old words back while they still are.
    private async Task ChangeText(Guid messageId, string text)
    {
        var before = Messages.FirstOrDefault(message => message.Key == messageId.ToString())?.Text;
        var changed = await Change(
            current => api.ChangeMessage(SpaceId, current.Id, messageId, text, null),
            "The text was not changed.");

        if (changed is null || before is null)
        {
            return;
        }

        toasts.Show(
            ChatRows.TextChanged,
            ToastKind.Info,
            new ToastAction(
                ChatRows.UndoLabel,
                () => Rendered(Change(current => api.ChangeMessage(SpaceId, current.Id, messageId, before, text), "The old text could not be put back.")),
                $"{ChatRows.UndoLabel}: {ChatRows.TextChanged.ToLowerInvariant()}"));
    }

    // Asks the server for a change to the conversation's messages and reads the conversation again, as showing
    // another version does. Returns what the server answered, or null when it refused, which the screen says.
    private async Task<TResult?> Change<TResult>(
        Func<ThreadSummary, Task<TResult>> ask,
        string notDone,
        bool ok = false,
        Action<TResult>? apply = null)
        where TResult : class?
    {
        if (changing || thread is null)
        {
            return null;
        }

        changing = true;
        problem = null;
        var enteredTimeline = false;
        TResult? answer = null;
        try
        {
            await timelineGate.WaitAsync(left);
            enteredTimeline = true;
            answer = await ask(thread);
            if (apply is null)
            {
                Take(await ReadLoaded(thread.Id, null, null, CancellationToken.None));
                run = run is { IsActive: true } ? run : null;
            }
            else
            {
                apply(answer);
            }
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped changing thread {ThreadId}", thread?.Id);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            answer = null;
            toasts.Show($"{notDone} {Failures.Sentence(exception, "Check that the server is running.")}", ToastKind.Error);
        }
        finally
        {
            if (enteredTimeline)
            {
                timelineGate.Release();
            }

            changing = false;
        }

        await TakeReportedChanges();
        return answer;
    }

    // The server shows the other version with what followed it; the conversation is read again to show it.
    private async Task ShowVersion(Guid messageId)
    {
        if (changing || thread is null)
        {
            return;
        }

        changing = true;
        problem = null;
        var enteredTimeline = false;
        try
        {
            await timelineGate.WaitAsync(left);
            enteredTimeline = true;
            await api.ShowMessageVersion(SpaceId, thread.Id, messageId);
            Take(await ReadLoaded(thread.Id, null, null, CancellationToken.None));
            run = run is { IsActive: true } ? run : null;
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped changing thread {ThreadId}", thread?.Id);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            problem = $"The other version was not shown. {Failures.Sentence(exception, "Check that the server is running.")}";
        }
        finally
        {
            if (enteredTimeline)
            {
                timelineGate.Release();
            }

            changing = false;
        }

        await TakeReportedChanges();
    }

    #endregion

    #region Reactions

    /// <summary>
    /// Adds or removes the person's reaction with <paramref name="key"/> on a message. The message changes at once,
    /// including dropping the opposite of good or bad; the server's list then takes its place. On failure the message
    /// goes back and a toast says so. Nothing is queued for later.
    /// </summary>
    public async Task React(Guid messageId, string key)
    {
        if (thread is not { } current || ReadOnly || gone || loading || missing || LoadFailed)
        {
            return;
        }

        var message = stored.FirstOrDefault(found => found.Id == messageId);

        if (message is not { Position: not null, Withheld: false })
        {
            return;
        }

        var before = message.Reactions ?? [];
        var mine = before.Any(summary => summary.Key == key && summary.Mine);
        stored = [.. stored.Select(found => found.Id == messageId ? found with { Reactions = WithReaction(before, key) } : found)];
        Changed();

        try
        {
            var answer = mine
                ? await api.Unreact(SpaceId, current.Id, messageId, key, left)
                : await api.React(SpaceId, current.Id, messageId, key, left);
            stored = [.. stored.Select(found => found.Id == messageId ? found with { Reactions = answer } : found)];
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped saving a reaction on message {MessageId}", messageId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A reaction on message {MessageId} could not be saved", messageId);
            stored = [.. stored.Select(found => found.Id == messageId ? found with { Reactions = before } : found)];
            toasts.Show($"DroverHand could not save that reaction. {Failures.Sentence(exception)}", ToastKind.Error);
        }
        finally
        {
            Changed();
        }
    }

    /// <summary>
    /// Reads one message's reactions again when a signal says they changed, and puts them on the message. Nothing
    /// else about the conversation is read.
    /// </summary>
    public async Task ReadReactions(Guid messageId)
    {
        if (thread is not { } current || gone || loading || missing || LoadFailed || stored.All(found => found.Id != messageId))
        {
            return;
        }

        try
        {
            var answer = await api.ListReactions(SpaceId, current.Id, messageId, left);
            stored = [.. stored.Select(found => found.Id == messageId ? found with { Reactions = answer } : found)];
            Changed();
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("Stopped reading the reactions of message {MessageId}", messageId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The reactions of message {MessageId} could not be read", messageId);
        }
    }

    // The message with the person's reaction toggled, the opposite of good or bad dropped, and the keys in bar order.
    private static IReadOnlyList<ReactionSummary> WithReaction(IReadOnlyList<ReactionSummary> before, string key)
    {
        var opposite = key switch
        {
            "good" => "bad",
            "bad" => "good",
            _ => null,
        };
        List<ReactionSummary> next = [.. before.Where(summary => summary.Key != opposite)];
        var index = next.FindIndex(summary => summary.Key == key);

        if (index < 0)
        {
            next.Add(new(key, 1, true));
        }
        else if (next[index].Mine)
        {
            if (next[index].Count > 1)
            {
                next[index] = next[index] with { Count = next[index].Count - 1, Mine = false };
            }
            else
            {
                next.RemoveAt(index);
            }
        }
        else
        {
            next[index] = next[index] with { Count = next[index].Count + 1, Mine = true };
        }

        return [.. next.OrderBy(summary => ChatRows.ReactionPlace(summary.Key))];
    }

    #endregion

    #region Attaching Files

    private Task<FileText> ReadWhole(SharedFile file) => api.ReadFileText(SpaceId, file.Id, FileWords.MaxShownCharacters);

    // The conversation's thread, made now when it has none: the main one through its bot, a new side chat from its
    // first message or its first file, whichever comes first.
    private Task<ThreadSummary> OpenThread() =>
        thread is not null ? Task.FromResult(thread) : opening ??= MakeThread();

    private async Task<ThreadSummary> MakeThread()
    {
        try
        {
            thread = Main ? await api.OpenMainThread(SpaceId, Bot.Id) : await StartSideChat();
            return thread;
        }
        finally
        {
            opening = null;
        }
    }

    // A file goes to the server as soon as it is chosen, so Send has nothing left to wait for once each is ready. A
    // new side chat gets its thread now, from its first file, since a file belongs to a conversation.
    private async Task Attach(IReadOnlyList<IPickedFile> files)
    {
        // However the files arrived, a conversation that does not take them (read only, missing, still being read, not
        // read, or left) takes none: the cursor refusing a drop is only a hint to the person. It is asked again after
        // each wait, since the person may leave while the thread or the rules are on their way.
        if (!AcceptsFiles)
        {
            return;
        }

        problem = null;
        ThreadSummary shown;
        try
        {
            shown = await OpenThread();

            if (!AcceptsFiles)
            {
                return;
            }

            rules ??= await api.GetAttachmentRules(SpaceId, shown.Id);
            session.RememberFileLimit(rules.MaxFileBytes);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            problem = $"The files were not attached. {Failures.Sentence(exception, "Check that the server is running.")}";
            return;
        }

        if (!AcceptsFiles)
        {
            return;
        }

        foreach (var file in files)
        {
            var item = draft.Add(file.Name, file.Size, rules);

            if (item.Phase is UploadPhase.Uploading)
            {
                _ = Upload(file, item.Id, shown.Id, rules.MaxFileBytes);
            }
        }
    }

    // How far a file has got is said only where it can be measured. In a browser the request is read whole before it
    // is sent, so a number would only say that, and the chip says "Uploading" until the server answers.
    private async Task Upload(IPickedFile file, Guid id, Guid threadId, long maxBytes)
    {
        var progress = OperatingSystem.IsBrowser() ? null : new SentSoFar(sent => ui.Post(() =>
        {
            if (draft.Progress(id, sent))
            {
                Show();
            }
        }));

        var stage = UploadStage.Open;
        try
        {
            await using var content = await file.OpenRead(maxBytes, left);
            stage = UploadStage.Transfer;
            var uploaded = file.Size is 0
                ? await api.UploadFileWithUnverifiedSize(SpaceId, threadId, file.Name, content, maxBytes, progress, left)
                : await api.UploadFile(SpaceId, threadId, file.Name, content, file.Size, progress, left);

            // Taken off while it was on its way, or the conversation was left: the server keeps nothing nobody will
            // send, so this removal goes ahead even after leaving.
            if (!draft.Uploaded(id, uploaded))
            {
                stage = UploadStage.Remove;
                await api.RemoveFile(SpaceId, uploaded.Id, CancellationToken.None);
            }
        }
        catch (OperationCanceledException) when (left.IsCancellationRequested)
        {
            logger.LogDebug("An upload stopped because the conversation was left");
            return;
        }
        catch (Exception exception)
        {
            var status = exception switch
            {
                DroverApiException refused => (int?)refused.StatusCode,
                HttpRequestException transport => (int?)transport.StatusCode,
                _ => null,
            };
            logger.LogWarning(
                "Attachment failed during {Stage} with {ExceptionType} (cause {CauseType}, HTTP {StatusCode})",
                stage, exception.GetType(), exception.InnerException?.GetBaseException().GetType(), status);
            var reason = exception is DroverApiException apiFailure
                ? FileWords.RefusalFrom(apiFailure.Refusal)
                : FileRefusal.None;
            draft.Refused(id, status == (int)HttpStatusCode.RequestEntityTooLarge ? FileRefusal.TooLarge : reason);
        }

        Changed();
    }

    // A file taken off before sending is removed from the server too, when it got there.
    private async Task RemoveFile(Guid id)
    {
        if (draft.Remove(id) is not { } fileId)
        {
            return;
        }

        try
        {
            await api.RemoveFile(SpaceId, fileId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A file taken off a message could not be removed from the server");
        }
    }

    // Leaving the conversation with files attached and not sent removes them from the server, as taking each off
    // would. An app that is closed cannot do this; those files stay until they are removed.
    private void RemoveUnsentFiles()
    {
        foreach (var fileId in draft.FileIds.Except(inFlight))
        {
            _ = RemoveQuietly(fileId);
        }

        draft.Clear();
    }

    private async Task RemoveQuietly(Guid fileId)
    {
        try
        {
            await api.RemoveFile(SpaceId, fileId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A file left unsent could not be removed from the server");
        }
    }

    #endregion

    #region Watching A Run

    // A bot's side of handed work is one child run. While it is out, its calls are not settled as history: the child is
    // followed live, on its tree's stream, since a child run has no stream of its own. Once it has ended, what is
    // stored says everything.
    private async Task FollowHandedWork(Guid threadId)
    {
        var runId = stored.Select(message => message.RunId).FirstOrDefault(id => id is not null);
        var child = runId is { } id ? await FindRun(id) : null;

        if (child is null || child.Status is not ("queued" or "running" or "waiting"))
        {
            handedRunTiming = child is { FinishedAt: { } end }
                ? new(child.Id, child.Status, child.StartedAt, end)
                : null;
            history = await LoadWholeToolHistory(threadId, null);
            return;
        }

        history = await LoadWholeToolHistory(threadId, child.Id);
        run = RunView.Start(child.Id);
        watch = new();
        _ = FollowUntilDone(threadId, child.RootRunId, child.Id, watch.Token);
    }

    // Without the run, the side still reads as its stored messages and log tell it.
    private async Task<RunSummary?> FindRun(Guid runId)
    {
        try
        {
            return await api.GetRun(SpaceId, runId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "Run {RunId} could not be read to follow it", runId);
            return null;
        }
    }

    private async Task FollowUntilDone(Guid threadId, Guid rootRunId, Guid runId, CancellationToken cancellationToken)
    {
        var tree = RunView.Start(rootRunId);
        try
        {
            await foreach (var batch in api.WatchRun(SpaceId, rootRunId, dropped: ConnectionDropped, connected: ConnectionRestored, cancellationToken: cancellationToken).Batched(catchUpWindow, cancellationToken))
            {
                tree = RunReducer.Apply(tree, batch);
                (run, reconnecting) = (tree.Find(runId) ?? run, null);
                Changed();

                if (run is { IsActive: false })
                {
                    break;
                }
            }

            stored = await api.ListMessages(SpaceId, threadId, cancellationToken);
            history = await LoadWholeToolHistory(threadId, null, cancellationToken);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug("Stopped following run {RunId}", runId);
            return;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            (reconnecting, problem) = (null, $"DroverHand lost track of this work. {Failures.Sentence(exception)} Reload the page to see how it ended.");
        }

        Changed();
    }

    // The run watched before keeps its tool calls on screen as history.
    private void Watch(Guid runId)
    {
        StopWatching();
        history = history.With(run);
        run = RunView.Start(runId);
        watch = new();
        _ = WatchUntilDone(thread!.Id, runId, watch.Token);
    }

    private void StopWatching()
    {
        watch?.Cancel();
        watch?.Dispose();
        watch = null;
    }

    // Reads the run's events as they happen and shows what arrived together as one change, so a run picked up again after
    // the app was away lands where it is now instead of replaying step by step. The reader reconnects by itself and never
    // repeats or skips an event, so the text on screen is exactly what the bot has said so far.
    private async Task WatchUntilDone(Guid threadId, Guid runId, CancellationToken cancellationToken)
    {
        var view = RunView.Start(runId);
        var offered = 0;
        try
        {
            await foreach (var batch in api.WatchRun(SpaceId, runId, dropped: ConnectionDropped, connected: ConnectionRestored, cancellationToken: cancellationToken).Batched(catchUpWindow, cancellationToken))
            {
                view = RunReducer.Apply(view, batch);

                if (view.OfferedRules.Count != offered)
                {
                    offered = view.OfferedRules.Count;
                    await RefreshSuggestions(threadId, cancellationToken);
                }

                (run, reconnecting, notice) = (view, null, view.Notice());
                await ReportBusy();
                await ReportHandoffs();
                Changed();
            }

            await timelineGate.WaitAsync(cancellationToken);
            try
            {
                Take(await ReadLoaded(threadId, null, runId, cancellationToken));
                (run, problem, notice) = (view, null, view.Notice());

                // A message sent just as the run ended is answered by a run of its own, which is followed next.
                thread = await api.GetThread(SpaceId, threadId, cancellationToken);
                await ThreadChanged(thread);
                await MarkSeen();
                if (thread.ActiveRunId is { } next && next != runId)
                {
                    Watch(next);
                    return;
                }
            }
            finally
            {
                timelineGate.Release();
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            // The person went to another conversation or left. Nothing to show.
            logger.LogDebug("Stopped watching run {RunId}", runId);
            return;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed in the {Screen}", nameof(ConversationViewModel));
            (run, reconnecting, problem) = (null, null, $"DroverHand lost track of this reply. {Failures.Sentence(exception)} Reload the page to see how it ended.");
        }

        await ReportBusy();
        await TakeReportedChanges();
        Changed();
    }

    // The reader calls this from its own loop each time the connection is lost, then tries again.
    private void ConnectionDropped(Exception cause)
    {
        logger.LogInformation(cause, "The event stream dropped and is being reconnected");
        ui.Post(() =>
        {
            reconnecting = "The connection dropped. Reconnecting.";
            Show();
        });
    }

    // The reader calls this each time it is through again. A run that is waiting on the person, or quiet, sends nothing
    // after a reconnect, so the notice goes now instead of with the next event.
    private void ConnectionRestored() => ui.Post(() =>
    {
        if (reconnecting is not null)
        {
            reconnecting = null;
            Show();
        }
    });

    #endregion

    #region Private Methods

    // Having the conversation open is seeing it, on every screen of the person's. If the server does not hear it, the
    // crew may still say there is something here until the next time; the conversation itself is unaffected.
    private async Task MarkSeen()
    {
        if (thread is null || !parameters.Opened || ReadOnly)
        {
            return;
        }

        try
        {
            await api.MarkThreadSeen(SpaceId, thread.Id);
            if (thread.Attention is { } attention)
            {
                thread = thread with { Attention = attention with { Failed = false, HasNew = false } };
                await ThreadChanged(thread);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "Thread {ThreadId} could not be marked seen", thread.Id);
        }
    }

    private Task ThreadChanged(ThreadSummary changed) => Tell(OnThreadChanged, changed with { LastActivityAt = DateTimeOffset.UtcNow });

    // The crew column draws work passing along its connectors, so it is told each time that work moves. A run that is
    // followed from its start tells it from nothing; a new run starts from nothing again.
    private async Task ReportHandoffs()
    {
        var now = run?.Handoffs() ?? reportedHandoffs.Clear();

        if (now.Count != reportedHandoffs.Count || now.Any(pair => !reportedHandoffs.TryGetValue(pair.Key, out var before) || before != pair.Value))
        {
            reportedHandoffs = now;
            await Tell<IReadOnlyDictionary<Guid, Handoff>>(OnHandoffsChanged, now);
        }
    }

    // The screen around the conversation lights the bot's head while it works here, so it is told when that starts and
    // stops, and it shows the controls beside the bot's screen for a request to take it over, so it is told of that too.
    private async Task ReportBusy()
    {
        if (Busy != reportedBusy)
        {
            reportedBusy = Busy;
            await Tell(OnBusyChanged, reportedBusy);
        }

        var waiting = LastWaitingTakeover(Build());

        if (waiting != reportedTakeover)
        {
            reportedTakeover = waiting;
            await Tell(OnTakeoverChanged, waiting);
        }
    }

    private static Takeover? LastWaitingTakeover(IReadOnlyList<ChatMessage> messages)
    {
        if (messages is PrefixWithTailList joined)
        {
            var inTail = LastWaitingTakeoverIn(joined.Tail);
            return inTail ?? (joined.PrefixHasWaitingTakeover ? LastWaitingTakeoverIn(joined.Prefix) : null);
        }

        return LastWaitingTakeoverIn(messages);
    }

    private static Takeover? LastWaitingTakeoverIn(IReadOnlyList<ChatMessage> messages)
    {
        for (var i = messages.Count - 1; i >= 0; i--)
        {
            var tools = messages[i].Tools;
            for (var t = tools.Count - 1; t >= 0; t--)
            {
                if (tools[t].Takeover is { Waits: true } waiting)
                {
                    return waiting;
                }
            }
        }

        return null;
    }

    private static Task Tell<T>(Func<T, Task>? listener, T value) => listener?.Invoke(value) ?? Task.CompletedTask;

    // The same change around a handler's work, keeping what it answers for the composer to hear.
    private async Task<T> Rendered<T>(Task<T> work)
    {
        if (!work.IsCompleted)
        {
            Changed();
        }

        try
        {
            return await work;
        }
        finally
        {
            Changed();
        }
    }

    // Worked out again only when something it reads has changed: each run event redraws the conversation, and
    // ReportBusy asks for it between those draws.
    private IReadOnlyList<ChatMessage> Build()
    {
        var inputs = new BuildInputs(stored, run, history, parameters, thread, session.Current, session.Space, loading, loadProblem, sending, changing);
        if (builtFrom?.Matches(inputs) is not true)
        {
            (built, builtFrom) = (Rebuild(), inputs);
        }

        return built;
    }

    private IReadOnlyList<ChatMessage> Rebuild()
    {
        var handover = CurrentHandover();
        var reader = Reader;
        var cardReader = session.Current is { } person ? new CardReader(person.UserId, ReadOnly, thread?.IsShared is true) : null;
        var idle = !ReadOnly && !loading && !LoadFailed && !sending && !changing && !Working && thread is not null;

        if (!idle && run is { IsActive: true } activeRun && stored.Count > 0 && !RunOverlapsStored(stored, activeRun))
        {
            return RebuildStreaming(activeRun, handover, reader, cardReader);
        }

        streamingPrefix = null;
        var timeline = ChatTimeline.Merge(stored, run);
        var messages = timeline
            .ToChatMessages(
                history.With(run),
                run,
                fileId => api.FileAddress(SpaceId, fileId),
                handover,
                reader,
                cardReader)
            .OfferingVersions(idle: idle)
            .InTurns();
        return AttachOutreach(timeline, AttachSuggestions(timeline, messages));
    }

    // While a run streams, only the active run's messages and tool calls change; the historical stored messages stay
    // identical by reference so MessageList skips redrawing them and Build() runs in O(active run) time.
    private PrefixWithTailList RebuildStreaming(
        RunView activeRun,
        Handover handover,
        UsageReader? reader,
        CardReader? cardReader)
    {
        var prefixKey = new StreamingPrefixKey(stored, history, handover, reader, cardReader, thread?.Id);
        if (streamingPrefix is null || !streamingPrefix.Key.Matches(prefixKey))
        {
            var storedTimeline = ChatTimeline.Merge(stored, null);
            var prefixMessages = storedTimeline
                .ToChatMessages(
                    history,
                    null,
                    fileId => api.FileAddress(SpaceId, fileId),
                    handover,
                    reader,
                    cardReader)
                .OfferingVersions(idle: false)
                .InTurns();
            prefixMessages = AttachOutreach(storedTimeline, AttachSuggestions(storedTimeline, prefixMessages));
            streamingPrefix = new(prefixKey, prefixMessages, LastWaitingTakeoverIn(prefixMessages) is not null);
        }

        var tailTimeline = ChatTimeline.Merge([], activeRun);
        var tailMessages = tailTimeline
            .ToChatMessages(
                history.With(activeRun),
                activeRun,
                fileId => api.FileAddress(SpaceId, fileId),
                handover,
                reader,
                cardReader)
            .OfferingVersions(idle: false)
            .InTurns();
        tailMessages = AttachOutreach(tailTimeline, AttachSuggestions(tailTimeline, tailMessages));
        return new PrefixWithTailList(streamingPrefix.Messages, tailMessages, streamingPrefix.HasWaitingTakeover);
    }

    private static bool RunOverlapsStored(IReadOnlyList<MessageResponse> messages, RunView activeRun)
    {
        for (var i = messages.Count - 1; i >= 0; i--)
        {
            var storedMessage = messages[i];
            if (storedMessage.Position is null || storedMessage.RunId == activeRun.RunId)
            {
                return true;
            }

            foreach (var runMessage in activeRun.Messages)
            {
                if (runMessage.Id == storedMessage.Id)
                {
                    return true;
                }
            }
        }

        return false;
    }

    private Handover CurrentHandover()
    {
        var spaceId = SpaceId;
        var canEdit = CanEditBot;
        if (cachedHandover is { } cached
            && cached.BotId == Bot.Id
            && cached.BotName == Bot.Name
            && cached.SpaceId == spaceId
            && cached.CanEditBot == canEdit
            && ReferenceEquals(cached.Crew, parameters.Crew)
            && ReferenceEquals(cached.WorkAddress, parameters.WorkAddress))
        {
            return cached.Value;
        }

        var handover = new Handover(
            Bot.Name,
            parameters.Crew.ToDictionary(bot => bot.Id, bot => bot.Name),
            parameters.WorkAddress,
            BotId: Bot.Id,
            LimitsAddress: canEdit ? Addresses.BotLimits : null,
            HandoffAddress: Addresses.Moment,
            Pictures: parameters.Crew
                .Where(bot => bot.Avatar?.FileId is not null)
                .ToDictionary(bot => bot.Id, bot => api.FileAddress(spaceId, bot.Avatar!.FileId!.Value)),
            SheetPictures: parameters.Crew
                .Where(bot => bot.Avatar?.SheetFileId is not null)
                .ToDictionary(bot => bot.Id, bot => api.FileAddress(spaceId, bot.Avatar!.SheetFileId!.Value)),
            Sheets: parameters.Crew
                .Where(bot => bot.Avatar?.Sheet is not null)
                .ToDictionary(bot => bot.Id, bot => bot.Avatar!.Sheet!));
        cachedHandover = new(Bot.Id, Bot.Name, spaceId, canEdit, parameters.Crew, parameters.WorkAddress, handover);
        return handover;
    }


    // A message the bot wrote on its own carries its row of chips. It stands under the bot's words, never under a person's.
    private IReadOnlyList<ChatMessage> AttachOutreach(
        IReadOnlyList<MessageView> timeline,
        IReadOnlyList<ChatMessage> messages)

    {
        Dictionary<string, MessageView> said = [];

        foreach (var message in timeline)
        {
            if (message.Outreach is not null)
            {
                said[message.Id.ToString()] = message;
            }
        }

        if (said.Count == 0 || thread is null)
        {
            return messages;
        }

        var threadId = thread.Id;
        return
        [
            .. messages.Select(message =>
                !message.FromPerson && said.TryGetValue(message.Key, out var found)
                    ? message with { Outreach = OutreachCardFor(threadId, found.Id, found.Outreach!) }
                    : message),
        ];
    }


    private OutreachCardViewModel OutreachCardFor(Guid threadId, Guid messageId, OutreachResponse stored)

    {
        if (outreachCards.TryGetValue(messageId, out var card))
        {
            card.ApplyStored(stored);
            return card;
        }

        var made = new OutreachCardViewModel(api, SpaceId, Bot.Id, threadId, messageId, stored, logger);
        outreachCards[messageId] = made;
        return made;
    }

    // The server already sends a suggestion only to the person who wrote the message. The card is still kept to that
    // person's own message here.
    private IReadOnlyList<ChatMessage> AttachSuggestions(
        IReadOnlyList<MessageView> timeline,
        IReadOnlyList<ChatMessage> messages)
    {
        Dictionary<string, RuleSuggestionResponse> offered = [];

        foreach (var message in timeline)
        {
            if (message.Suggestion is { } suggestion)
            {
                offered[message.Id.ToString()] = suggestion;
            }
        }

        if (offered.Count == 0)
        {
            return messages;
        }

        return
        [
            .. messages.Select(message =>
                message.FromPerson && message.Owned && offered.TryGetValue(message.Key, out var suggestion)
                    ? message with { Suggestion = CardFor(suggestion) }
                    : message),
        ];
    }

    private RuleSuggestionCardViewModel CardFor(RuleSuggestionResponse suggestion)
    {
        if (suggestionCards.TryGetValue(suggestion.Id, out var card))
        {
            card.ApplyStored(suggestion);
            return card;
        }

        var made = new RuleSuggestionCardViewModel(api, SpaceId, suggestion, Bot.Name, logger);
        suggestionCards[suggestion.Id] = made;
        return made;
    }

    private async Task RefreshSuggestions(Guid threadId, CancellationToken cancellationToken)
    {
        await timelineGate.WaitAsync(cancellationToken);
        try
        {
            var listed = await ReadLoadedMessages(threadId, cancellationToken);
            stored = WithSuggestions(stored, listed.Messages);
        }
        finally
        {
            timelineGate.Release();
        }
    }

    private static IReadOnlyList<MessageResponse> WithSuggestions(
        IReadOnlyList<MessageResponse> current,
        IReadOnlyList<MessageResponse> listed)
    {
        var byId = listed.ToDictionary(message => message.Id);
        return
        [
            .. current.Select(message =>
                byId.TryGetValue(message.Id, out var found) && found.Suggestion != message.Suggestion
                    ? message with { Suggestion = found.Suggestion }
                    : message),
        ];
    }

    // What a handler changed is shown when it first waits and again when it is done, as a screen does.
    private async Task Rendered(Task work)
    {
        if (!work.IsCompleted)
        {
            Changed();
        }

        try
        {
            await work;
        }
        finally
        {
            Changed();
        }
    }

    private void Changed() => draws.Request();

    private TimeSpan? UntilIdle() =>
        Working ? null : BotLookState.UntilIdle(Messages.Count > 0 ? Messages.Max(message => message.At) : null, clock.GetUtcNow());

    // The head goes Idle with nothing else changing, so the screen is asked to look again at that moment.
    private void AwaitIdle()
    {
        idleTimer?.Dispose();
        idleTimer = UntilIdle() is { } left && left > TimeSpan.Zero
            ? clock.CreateTimer(_ => ui.Post(Changed), null, left, Timeout.InfiniteTimeSpan)
            : null;
    }

    // Everything the screen reads is worked out here, once for each change, on the interface's thread.
    private void Show()
    {
        if (gone)
        {
            return;
        }

        Messages = Build();
        ShowList();
        ShowComposer();
        AwaitIdle();
        OnPropertyChanged(string.Empty);
        _ = AfterShown();
    }

    private void DisplayChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (change.PropertyName is nameof(ConversationDisplaySettings.ShowStatusBar) or nameof(ConversationDisplaySettings.ShowReplyMetrics))
        {
            ShowList();
            OnPropertyChanged(string.Empty);
        }
    }

    private void ShowList()
    {
        List.Messages = Messages;
        List.BotId = Bot.Id;
        List.Loading = loading;
        List.BotName = Bot.Name;
        List.BotHue = BotIdentity.Hue(Bot.Id);
        List.BotPicture = Bot.Avatar?.FileId is { } picture ? api.FileAddress(SpaceId, picture) : null;
        List.BotSheetAddress = Bot.Avatar?.SheetFileId is { } sheet ? api.FileAddress(SpaceId, sheet) : null;
        List.BotSheet = Bot.Avatar?.Sheet;
        List.Thinking = Thinking;
        List.Working = Working;
        List.Waiting = Waiting;
        List.Run = run;
        List.LastRunTiming = ReadOnly ? handedRunTiming : thread?.LastRunTiming;
        List.ModelIsChosen = Composer.ChosenModel != ComposerViewModel.BotsOwnModel;
        List.Model = Composer.ActiveModelName ?? (List.ModelIsChosen ? Composer.ChosenModel : Bot.Model);
        List.Status.Enabled = display?.ShowStatusBar ?? true;
        List.Status.MetricsOnReplies = display?.ShowReplyMetrics ?? false;
        List.Asker = ReadOnly ? Asker : null;
        List.Problem = problem;
        List.Notice = Notice;
        List.ForgottenNotes = forgottenNotes;
        List.MemoryHref = Addresses.Memory(Bot.Id);
        List.LimitsHref = CanEditBot ? Addresses.BotLimits(Bot.Id) : null;
        List.Failure = Failure;
        List.Retrying = retrying;
        List.Changing = changing;
        List.CanReact = !ReadOnly && !gone && !loading && !LoadFailed && !missing;
        List.Moment = parameters.Moment;
        List.MoreBefore = hasEarlier && !ReadOnly;
        List.Takeovers = Takeovers;
        List.RunAddress = Main ? RunAddressFor(Bot.Id) : null;
        List.Update();
    }

    private Func<Guid, string> RunAddressFor(Guid botId)
    {
        if (cachedRunAddress is null || cachedRunAddressBotId != botId)
        {
            cachedRunAddressBotId = botId;
            cachedRunAddress = runId => Addresses.Activity(botId, runId);
        }

        return cachedRunAddress;
    }

    private void ShowComposer()
    {
        Composer.BotName = Bot.Name;
        Composer.ModelConnectionName = parameters.ModelConnectionName;
        Composer.Running = Working;
        Composer.Disabled = loading || LoadFailed;
        Composer.FieldDescription = LoadFailed ? FieldUnavailableHint : string.Empty;
        Composer.TakesFiles = AcceptsFiles;
        Composer.Sending = sending;

        var items = draft.Items;
        if (!items.SequenceEqual(Composer.Attachments))
        {
            Composer.Attachments = items;
        }
    }

    #endregion

    #region Nested Types

    private enum UploadStage
    {
        Open,
        Transfer,
        Remove,
    }

    private sealed class SentSoFar(Action<long> heard) : IProgress<long>
    {
        public void Report(long value) => heard(value);
    }

    // The tool calls read from some runs' logs, and the runs read.
    private sealed record ToolHistoryPiece(ImmutableDictionary<Guid, ToolCallView> Calls, ImmutableHashSet<Guid> Runs);

    // A page of the conversation, with the tool calls of its runs not read before.
    private sealed record PageRead(MessagePageResponse Page, ToolHistoryPiece History);

    // What the conversation is worked out from. The same objects, and the same flags, give the same conversation.
    private sealed record BuildInputs(
        IReadOnlyList<MessageResponse> Stored,
        RunView? Run,
        ImmutableDictionary<Guid, ToolCallView> History,
        ConversationParameters Parameters,
        ThreadSummary? Thread,
        SessionResponse? Person,
        SpaceSummary? Space,
        bool Loading,
        string? LoadProblem,
        bool Sending,
        bool Changing)
    {
        public bool Matches(BuildInputs other) =>
            ReferenceEquals(Stored, other.Stored)
            && ReferenceEquals(Run, other.Run)
            && ReferenceEquals(History, other.History)
            && ReferenceEquals(Parameters, other.Parameters)
            && ReferenceEquals(Thread, other.Thread)
            && ReferenceEquals(Person, other.Person)
            && Space == other.Space
            && (Loading, LoadProblem, Sending, Changing) == (other.Loading, other.LoadProblem, other.Sending, other.Changing);
    }

    private sealed record HandoverCache(
        Guid BotId,
        string BotName,
        Guid SpaceId,
        bool CanEditBot,
        IReadOnlyList<BotSummary> Crew,
        Func<Guid, Guid, string>? WorkAddress,
        Handover Value);

    private sealed record StreamingPrefixKey(
        IReadOnlyList<MessageResponse> Stored,
        ImmutableDictionary<Guid, ToolCallView> History,
        Handover Handover,
        UsageReader? Reader,
        CardReader? CardReader,
        Guid? ThreadId)
    {
        public bool Matches(StreamingPrefixKey other) =>
            ReferenceEquals(Stored, other.Stored)
            && ReferenceEquals(History, other.History)
            && ReferenceEquals(Handover, other.Handover)
            && Reader == other.Reader
            && CardReader == other.CardReader
            && ThreadId == other.ThreadId;
    }

    private sealed record StreamingPrefixCache(
        StreamingPrefixKey Key,
        IReadOnlyList<ChatMessage> Messages,
        bool HasWaitingTakeover);

    #endregion
}

/// <summary>
/// A zero-copy concatenation of an unchanged historical prefix and an active streaming tail, so streaming chunks do
/// not copy or rebuild the entire conversation list.
/// </summary>
internal sealed class PrefixWithTailList(
    IReadOnlyList<ChatMessage> prefix,
    IReadOnlyList<ChatMessage> tail,
    bool prefixHasWaitingTakeover) : IReadOnlyList<ChatMessage>
{
    #region Properties

    public IReadOnlyList<ChatMessage> Prefix => prefix;

    public IReadOnlyList<ChatMessage> Tail => tail;

    public bool PrefixHasWaitingTakeover => prefixHasWaitingTakeover;

    public int Count => prefix.Count + tail.Count;

    public ChatMessage this[int index] => index < prefix.Count ? prefix[index] : tail[index - prefix.Count];

    #endregion

    #region Public Methods

    public IEnumerator<ChatMessage> GetEnumerator()
    {
        for (var i = 0; i < prefix.Count; i++)
        {
            yield return prefix[i];
        }

        for (var i = 0; i < tail.Count; i++)
        {
            yield return tail[i];
        }
    }

    System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();

    #endregion
}
