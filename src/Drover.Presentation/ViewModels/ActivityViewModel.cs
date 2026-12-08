namespace Drover.Presentation.ViewModels;

/// <summary>What the runs list shows. Waiting calls stay listed beside it.</summary>
public enum ActivityState
{
    Loading,
    Failed,
    Empty,
    NoMatch,
    Listed,
}

/// <summary>One filter value the address can carry, and the words for it.</summary>
public sealed record ActivityChoice(string Value, string Label);

/// <summary>
/// Bot, outcome, and how a run started, in the form the Activity address carries.
/// Wire values are the ones the runs list accepts.
/// </summary>
public sealed record ActivityQuery(Guid? BotId, string? Outcome, string? Started)
{
    #region Constants

    public const string Path = "/activity";

    #endregion

    #region Properties

    public static IReadOnlyList<ActivityChoice> Outcomes { get; } =
    [
        new("queued", "Queued"),
        new("running", "Working"),
        new("waiting", "Waiting"),
        new("completed", "Finished"),
        new("failed", "Failed"),
        new("cancelled", "Cancelled"),
    ];

    public static IReadOnlyList<ActivityChoice> Starts { get; } =
    [
        new("message", "You asked"),
        new("schedule", "Routine"),
        new("delegation", "Handed over"),
        new("initiative", "On its own"),
    ];

    public string Address
    {
        get
        {
            List<string> query = [];

            if (BotId is { } bot)
            {
                query.Add($"bot={bot}");
            }

            if (Outcome is { Length: > 0 } outcome)
            {
                query.Add($"outcome={Uri.EscapeDataString(outcome)}");
            }

            if (Started is { Length: > 0 } started)
            {
                query.Add($"started={Uri.EscapeDataString(started)}");
            }

            return query.Count == 0 ? Path : $"{Path}?{string.Join('&', query)}";
        }
    }

    #endregion

    #region Public Methods

    public static ActivityQuery Read(string address)
    {
        var query = AddressParts.ReadQuery(AddressParts.Split(address).Query);
        return new(GuidOf(query, "bot"), Wire(query, "outcome", Outcomes), Wire(query, "started", Starts));
    }

    public static string? OutcomeWire(string? value) => Wire(value, Outcomes);

    public static string? StartedWire(string? value) => Wire(value, Starts);

    #endregion

    #region Private Methods

    private static string? Wire(IReadOnlyDictionary<string, string> query, string name, IReadOnlyList<ActivityChoice> allowed) =>
        query.TryGetValue(name, out var value) ? Wire(value, allowed) : null;

    private static string? Wire(string? value, IReadOnlyList<ActivityChoice> allowed) =>
        value is not null && allowed.Any(choice => choice.Value == value) ? value : null;

    private static Guid? GuidOf(IReadOnlyDictionary<string, string> query, string name) =>
        query.TryGetValue(name, out var value) && Guid.TryParse(value, out var id) ? id : null;

    #endregion
}

/// <summary>One run as the list shows it.</summary>
public sealed record ActivityRunRow(
    Guid Id,
    string Outcome,
    string Started,
    string Line,
    string Timing,
    string Name,
    string Conversation);

/// <summary>One call waiting for the person.</summary>
public sealed record ActivityWaitingRow(
    Guid Id,
    string Kind,
    string Sentence,
    string Arguments,
    string When,
    string SelectName,
    bool CanApprove,
    bool CanDeny,
    bool CanOpen,
    string? Decided,
    string? Problem);

/// <summary>The confirmation shown before a bulk answer is sent. Nothing is sent until it is confirmed.</summary>
public sealed record ActivityConfirmation(bool Approve, string Title, IReadOnlyList<ActivityConfirmLine> Lines);

/// <summary>One selected call in that confirmation, with its arguments in full.</summary>
public sealed record ActivityConfirmLine(Guid Id, string Sentence, string Arguments);

/// <summary>
/// The Activity lists: calls waiting for the person, and the runs they can see, a page at a time.
/// Filters live in the address. New runs wait until the person asks to see them. The screen that draws this is separate.
/// </summary>
public sealed class ActivityViewModel(
    DroverApi api,
    SessionState session,
    Navigator navigation,
    ILogger<ActivityViewModel> logger) : ObservableObject, IDisposable
{
    #region Private Fields

    public const string Loading = "Loading activity.";

    public const string EmptyTitle = "No runs yet";

    public const string EmptyLine = "Runs appear here when a bot starts work.";

    public const string NoMatchTitle = "No runs match these filters";

    public const string ClearFiltersLabel = "Clear filters";

    public const string TryAgainLabel = "Try again";

    public const string ShowEarlierRunsLabel = "Show earlier runs";

    public const string ShowMoreWaitingLabel = "Show more calls";

    public const string ApproveLabel = "Approve";

    public const string DenyLabel = "Deny";

    public const string OpenLabel = "Open";

    public const string ApproveSelectedLabel = "Approve selected";

    public const string DenySelectedLabel = "Deny selected";

    public const string ClearSelectionLabel = "Clear";

    private readonly List<RunRow> runs = [];

    private readonly List<RunRow> held = [];

    private readonly List<WaitingOnCaller> waiting = [];

    private readonly HashSet<Guid> selected = [];

    private readonly Dictionary<Guid, string> decided = [];

    private readonly Dictionary<Guid, string> problems = [];

    private readonly HashSet<Guid> answering = [];

    private readonly Dictionary<Guid, BotSummary> bots = [];

    private readonly Dictionary<Guid, BotScheduleResponse> schedules = [];

    private readonly ListWindow<ActivityRunRow> runWindow = new(row => row.Id.ToString())
    {
        StartAtBeginning = true,
        Page = 30,
        Step = 15,
        Most = 60,
    };

    private readonly ListWindow<ActivityWaitingRow> waitingWindow = new(row => row.Id.ToString())
    {
        StartAtBeginning = true,
        Page = 30,
        Step = 15,
        Most = 60,
    };

    private List<ActivityRunRow> presentedRuns = [];

    private List<ActivityWaitingRow> presentedWaiting = [];

    private CancellationTokenSource? requests;

    private int generation;

    private Guid? spaceId;

    private Guid? runsNext;

    private string? waitingNext;

    private int waitingPages;

    private bool ready;

    private bool schedulesLoaded;

    private bool loadingRuns;

    private bool loadingWaiting;

    private bool sending;

    private bool refreshing;

    private bool disposed;

    private string? loadProblem;

    private ActivityConfirmation? confirmation;

    private string? bulkResult;

    #endregion

    #region Properties

    public ActivityState State => loadProblem is not null ? ActivityState.Failed
        : !ready ? ActivityState.Loading
        : runs.Count == 0 && HasFilters ? ActivityState.NoMatch
        : runs.Count == 0 ? ActivityState.Empty
        : ActivityState.Listed;

    public bool HasFilters => Bot is not null || Outcome is not null || Started is not null;

    public Guid? Bot { get; private set; }

    public string? Outcome { get; private set; }

    public string? Started { get; private set; }

    public string Address => new ActivityQuery(Bot, Outcome, Started).Address;

    public string? FailureWords => loadProblem is null ? null : $"Drover could not load activity. {loadProblem}";

    public string? EarlierProblem { get; private set; }

    public string? RefreshProblem { get; private set; }

    public IReadOnlyList<ActivityRunRow> Runs => presentedRuns;

    public IReadOnlyList<ActivityWaitingRow> Waiting => presentedWaiting;

    public ListWindow<ActivityRunRow> RunWindow => runWindow;

    public ListWindow<ActivityWaitingRow> WaitingWindow => waitingWindow;

    public bool CanShowEarlierRuns => runWindow.Later > 0 || runsNext is not null;

    public bool CanShowMoreWaiting => waitingWindow.Later > 0 || waitingNext is { Length: > 0 };

    public string? NewRuns => held.Count == 0 ? null : ActivityWords.NewRuns(held.Count);

    public int NewRunCount => held.Count;

    public string? WaitingHeading
    {
        get
        {
            var count = waiting.Count(call => !decided.ContainsKey(call.Id));
            return count == 0 ? null : $"Waiting for you ({count})";
        }
    }

    public string? Selection => selected.Count == 0 ? null : $"{selected.Count} selected";

    public int SelectedCount => selected.Count;

    public ActivityConfirmation? Confirmation => confirmation;

    public string? BulkResult => bulkResult;

    #endregion

    #region Public Methods

    /// <summary>Reads filters from the address when it is the Activity address, then loads the lists.</summary>
    public Task Open()
    {
        if (AddressParts.Path(navigation.Current) == ActivityQuery.Path)
        {
            var query = ActivityQuery.Read(navigation.Current);
            Bot = query.BotId;
            Outcome = query.Outcome;
            Started = query.Started;
        }

        return Load();
    }

    public Task Load() => LoadLists();

    public Task TryAgain() => LoadLists();

    public Task ChooseBot(Guid? botId)
    {
        Bot = botId;
        return ApplyFilters();
    }

    public Task ChooseOutcome(string? outcome)
    {
        Outcome = ActivityQuery.OutcomeWire(outcome);
        return ApplyFilters();
    }

    public Task ChooseStarted(string? started)
    {
        Started = ActivityQuery.StartedWire(started);
        return ApplyFilters();
    }

    public Task ClearFilters()
    {
        Bot = null;
        Outcome = null;
        Started = null;
        return ApplyFilters();
    }

    public Task ShowEarlierRuns() => LoadEarlierRuns();

    public Task ShowMoreWaiting() => LoadMoreWaiting();

    /// <summary>Puts a step of the runs already read back on the page, toward the newest.</summary>
    public void ShowNewerRuns()
    {
        if (runWindow.ShowEarlier())
        {
            Publish();
        }
    }

    /// <summary>Puts a step of the waiting calls already read back on the page, toward the oldest wait.</summary>
    public void ShowNewerWaiting()
    {
        if (waitingWindow.ShowEarlier())
        {
            Publish();
        }
    }

    /// <summary>
    /// Reads the newest page again. Runs already listed update in place. Runs that were not listed are counted
    /// and held until <see cref="ShowNewRuns"/>.
    /// </summary>
    public Task Refresh() => RefreshLists();

    public async Task ShowNewRuns()
    {
        if (held.Count == 0 || disposed)
        {
            return;
        }

        var epoch = generation;

        if (requests is { } active)
        {
            await RememberSchedules(held, active.Token);
        }

        if (disposed || epoch != generation)
        {
            return;
        }

        List<RunRow> merged = [.. runs, .. held];
        runs.Clear();

        foreach (var row in merged.OrderByDescending(item => item.Id).DistinctBy(item => item.Id))
        {
            runs.Add(row);
        }

        held.Clear();
        ShowRuns();
        Publish();
    }

    public bool ReachRun(Guid id)
    {
        var reached = runWindow.Reach(id.ToString());

        if (reached)
        {
            Publish();
        }

        return reached;
    }

    public bool ReachWaiting(Guid id)
    {
        var reached = waitingWindow.Reach(id.ToString());

        if (reached)
        {
            Publish();
        }

        return reached;
    }

    /// <summary>Selects an approval, or clears it when it was already selected. Other kinds are not selectable.</summary>
    public void Select(Guid callId)
    {
        if (sending
            || confirmation is not null
            || decided.ContainsKey(callId)
            || answering.Contains(callId)
            || waiting.FirstOrDefault(call => call.Id == callId) is not { Kind: "approval" })
        {
            return;
        }

        if (!selected.Add(callId))
        {
            selected.Remove(callId);
        }

        ShowWaiting();
        Publish();
    }

    public void ClearSelection()
    {
        if (selected.Count == 0 || sending || confirmation is not null || answering.Count > 0)
        {
            return;
        }

        selected.Clear();
        ShowWaiting();
        Publish();
    }

    /// <summary>Builds the confirmation for the selected approvals. Nothing is sent.</summary>
    public void BeginApprove() => Begin(true);

    /// <summary>Builds the confirmation for denying the selected approvals. Nothing is sent.</summary>
    public void BeginDeny() => Begin(false);

    public void CancelConfirmation()
    {
        if (confirmation is null)
        {
            return;
        }

        confirmation = null;
        Publish();
    }

    /// <summary>Sends the confirmed answers, one call at a time, in the order the list shows them.</summary>
    public Task Confirm() => ConfirmSelection();

    public Task Approve(Guid callId) => AnswerOne(callId, true);

    public Task Deny(Guid callId) => AnswerOne(callId, false);

    /// <summary>Opens the conversation for a takeover or a secret. An approval is answered here.</summary>
    public void Open(Guid callId)
    {
        if (waiting.FirstOrDefault(call => call.Id == callId) is { Kind: "takeover" or "secret" } call)
        {
            navigation.NavigateTo(Addresses.Conversation(call.ThreadId));
        }
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        generation++;
        CancelRequests();
    }

    #endregion

    #region Private Methods

    private Task ApplyFilters()
    {
        navigation.NavigateTo(Address);
        return LoadLists();
    }

    private async Task LoadLists()
    {
        if (disposed)
        {
            return;
        }

        var keepsResult = sending;
        var token = Start();
        var epoch = generation;
        ready = false;
        loadProblem = null;
        EarlierProblem = null;
        RefreshProblem = null;

        if (!keepsResult)
        {
            bulkResult = null;
        }

        confirmation = null;
        runs.Clear();
        held.Clear();
        waiting.Clear();
        selected.Clear();
        decided.Clear();
        problems.Clear();
        answering.Clear();
        schedules.Clear();
        bots.Clear();
        schedulesLoaded = false;
        refreshing = false;
        loadingRuns = false;
        loadingWaiting = false;
        runsNext = null;
        waitingNext = null;
        waitingPages = 0;
        presentedRuns = [];
        presentedWaiting = [];
        Publish();

        try
        {
            await session.Load(token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation || session.Space is not { } space)
            {
                return;
            }

            spaceId = space.Id;
            bots.Clear();

            foreach (var bot in await api.ListBots(space.Id, token))
            {
                bots[bot.Id] = bot;
            }

            token.ThrowIfCancellationRequested();
            var page = await api.ListRuns(
                space.Id,
                botId: Bot,
                outcome: Outcome,
                started: Started,
                cancellationToken: token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            runs.AddRange(page.Runs);
            runsNext = page.Next;
            await RememberSchedules(runs, token);
            var calls = await api.ListWaiting(space.Id, cancellationToken: token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            waiting.AddRange(calls.Calls);
            waitingNext = calls.Next;
            waitingPages = 1;
            ShowRuns();
            ShowWaiting();
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Loading activity was canceled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (epoch != generation || token.IsCancellationRequested)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ActivityViewModel));
            runs.Clear();
            waiting.Clear();
            presentedRuns = [];
            presentedWaiting = [];
            runWindow.Show(presentedRuns);
            waitingWindow.Show(presentedWaiting);
            loadProblem = Failures.Sentence(exception);
        }
        finally
        {
            if (epoch == generation)
            {
                ready = true;
                Publish();
            }
        }
    }

    private async Task LoadEarlierRuns()
    {
        if (runWindow.ShowLater())
        {
            Publish();
            return;
        }

        if (runsNext is not { } after || spaceId is not { } space || requests is not { } active || loadingRuns)
        {
            return;
        }

        var token = active.Token;
        var epoch = generation;
        loadingRuns = true;
        EarlierProblem = null;
        Publish();

        try
        {
            var page = await api.ListRuns(space, after, Bot, Outcome, Started, cancellationToken: token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            foreach (var row in page.Runs)
            {
                if (runs.TrueForAll(item => item.Id != row.Id))
                {
                    runs.Add(row);
                }
            }

            runsNext = page.Next;
            await RememberSchedules(page.Runs, token);

            if (epoch != generation)
            {
                return;
            }

            ShowRuns();
            runWindow.ShowLater();
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Loading earlier runs was canceled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (epoch == generation && !token.IsCancellationRequested)
            {
                logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ActivityViewModel));
                EarlierProblem = Failures.Sentence(exception);
            }
        }
        finally
        {
            if (epoch == generation)
            {
                loadingRuns = false;
                Publish();
            }
        }
    }

    private async Task LoadMoreWaiting()
    {
        if (waitingWindow.ShowLater())
        {
            Publish();
            return;
        }

        if (waitingNext is not { Length: > 0 } after || spaceId is not { } space || requests is not { } active || loadingWaiting)
        {
            return;
        }

        var token = active.Token;
        var epoch = generation;
        loadingWaiting = true;
        EarlierProblem = null;
        Publish();

        try
        {
            var page = await api.ListWaiting(space, after, token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            foreach (var call in page.Calls)
            {
                if (waiting.TrueForAll(item => item.Id != call.Id))
                {
                    waiting.Add(call);
                }
            }

            waitingNext = page.Next;
            waitingPages++;
            ShowWaiting();
            waitingWindow.ShowLater();
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Loading more waiting calls was canceled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (epoch == generation && !token.IsCancellationRequested)
            {
                logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ActivityViewModel));
                EarlierProblem = Failures.Sentence(exception);
            }
        }
        finally
        {
            if (epoch == generation)
            {
                loadingWaiting = false;
                Publish();
            }
        }
    }

    private async Task RefreshLists()
    {
        if (spaceId is not { } space || requests is not { } active || !ready || refreshing || disposed)
        {
            return;
        }

        var token = active.Token;
        var epoch = generation;
        refreshing = true;
        RefreshProblem = null;

        try
        {
            var page = await api.ListRuns(
                space,
                botId: Bot,
                outcome: Outcome,
                started: Started,
                cancellationToken: token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            Apply(page.Runs, page.Next);
            await RememberSchedules(page.Runs, token);

            if (epoch != generation)
            {
                return;
            }

            ShowRuns();
            var calls = await api.ListWaiting(space, cancellationToken: token);
            token.ThrowIfCancellationRequested();

            if (epoch != generation)
            {
                return;
            }

            ApplyWaiting(calls);
            ShowWaiting();
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Refreshing activity was canceled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (epoch == generation && !token.IsCancellationRequested)
            {
                logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ActivityViewModel));
                RefreshProblem = Failures.Sentence(exception);
            }
        }
        finally
        {
            if (epoch == generation)
            {
                refreshing = false;
            }

            if (epoch == generation && !disposed)
            {
                Publish();
            }
        }
    }

    private void Apply(IReadOnlyList<RunRow> page, Guid? next)
    {
        if (runs.Count == 0)
        {
            held.Clear();

            foreach (var row in page)
            {
                runs.Add(row);
            }

            runsNext = next;
            return;
        }

        List<RunRow> arrived = [];

        foreach (var row in page)
        {
            var listed = runs.FindIndex(item => item.Id == row.Id);

            if (listed >= 0)
            {
                runs[listed] = row;
                continue;
            }

            var parked = held.FindIndex(item => item.Id == row.Id);

            if (parked >= 0)
            {
                held[parked] = row;
                continue;
            }

            arrived.Add(row);
        }

        if (arrived.Count > 0)
        {
            held.AddRange(arrived);
            held.Sort((left, right) => right.Id.CompareTo(left.Id));
        }
    }

    private void ApplyWaiting(WaitingPage page)
    {
        List<WaitingOnCaller> merged = [];
        List<Guid> gone = [];
        var last = page.Calls.Count == 0 ? null : page.Calls[^1];

        foreach (var call in waiting)
        {
            var fresh = page.Calls.FirstOrDefault(item => item.Id == call.Id);

            if (fresh is not null)
            {
                merged.Add(fresh);
            }
            else if (page.Next is null || (last is not null && PlaceOrder(call, last) <= 0))
            {
                gone.Add(call.Id);
            }
            else
            {
                merged.Add(call);
            }
        }

        foreach (var call in page.Calls)
        {
            if (waiting.TrueForAll(item => item.Id != call.Id))
            {
                merged.Add(call);
            }
        }

        waiting.Clear();
        waiting.AddRange(merged.OrderBy(call => call.Since ?? DateTimeOffset.MinValue).ThenBy(call => call.Id));

        if (waitingPages <= 1 || page.Next is null)
        {
            waitingNext = page.Next;
        }

        if (gone.Count > 0)
        {
            ReportGone(gone);
        }
    }

    private void ReportGone(IReadOnlyList<Guid> gone)
    {
        var dropped = selected.RemoveWhere(gone.Contains);

        foreach (var id in gone)
        {
            decided.Remove(id);
            problems.Remove(id);
        }

        if (confirmation is { } open)
        {
            List<ActivityConfirmLine> kept = [.. open.Lines.Where(line => !gone.Contains(line.Id))];
            confirmation = kept.Count == 0
                ? null
                : open with { Title = ActivityWords.Confirm(open.Approve, kept.Count), Lines = kept };
        }

        if (dropped > 0 && confirmation is null)
        {
            bulkResult = ActivityWords.BulkResult(false, 0, [.. Enumerable.Repeat(new ActivityElsewhere(null, "another person"), dropped)]);
        }
    }

    private async Task RememberSchedules(IEnumerable<RunRow> rows, CancellationToken token)
    {
        if (schedulesLoaded || spaceId is not { } space || !rows.Any(row => row.ScheduleId is not null))
        {
            return;
        }

        try
        {
            if (session.Space?.Role is "owner" or "admin")
            {
                Guid? after = null;

                do
                {
                    var page = await api.ListSpaceSchedules(space, after, token);
                    token.ThrowIfCancellationRequested();

                    foreach (var schedule in page.Schedules)
                    {
                        schedules[schedule.Id] = schedule;
                    }

                    after = page.Next;
                }
                while (after is not null);
            }
            else
            {
                foreach (var schedule in await api.ListMySchedules(space, token))
                {
                    schedules[schedule.Id] = schedule;
                }
            }

            schedulesLoaded = true;
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Loading routines for activity was canceled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogDebug(exception, "Routines could not be read for activity");
            schedulesLoaded = true;
        }
    }

    private void Begin(bool approve)
    {
        if (sending)
        {
            return;
        }

        var chosen = waiting
            .Where(call => selected.Contains(call.Id)
                && call.Kind == "approval"
                && !decided.ContainsKey(call.Id)
                && !answering.Contains(call.Id))
            .ToList();
        confirmation = chosen.Count == 0
            ? null
            : new ActivityConfirmation(
                approve,
                ActivityWords.Confirm(approve, chosen.Count),
                [.. chosen.Select(call => new ActivityConfirmLine(call.Id, Sentence(call), call.Arguments))]);
        bulkResult = null;
        Publish();
    }

    private async Task ConfirmSelection()
    {
        if (confirmation is not { } pending || sending || requests is not { } active)
        {
            return;
        }

        var token = active.Token;
        var epoch = generation;
        sending = true;
        confirmation = null;
        Publish();
        List<ActivityElsewhere> elsewhere = [];
        var completed = 0;
        var notSent = 0;

        try
        {
            foreach (var line in pending.Lines)
            {
                if (Stopped(epoch, token))
                {
                    notSent++;
                    continue;
                }

                if (answering.Contains(line.Id) || decided.ContainsKey(line.Id))
                {
                    continue;
                }

                var (counted, other) = await Decide(line.Id, pending.Approve);

                if (counted)
                {
                    completed++;
                }
                else if (other is null && Stopped(epoch, token))
                {
                    notSent++;
                }

                if (other is not null)
                {
                    elsewhere.Add(other);
                }
            }
        }
        finally
        {
            sending = false;

            if (!disposed)
            {
                if (completed > 0 || elsewhere.Count > 0 || notSent > 0)
                {
                    bulkResult = ActivityWords.BulkResult(pending.Approve, completed, elsewhere, notSent);
                }

                ShowWaiting();
                Publish();
            }
        }
    }

    private async Task AnswerOne(Guid callId, bool approve)
    {
        if (sending || answering.Contains(callId))
        {
            return;
        }

        var epoch = generation;
        await Decide(callId, approve);

        if (disposed || epoch != generation)
        {
            return;
        }

        ShowWaiting();
        Publish();
    }

    private async Task<(bool Counted, ActivityElsewhere? Elsewhere)> Decide(Guid id, bool approve)
    {
        if (spaceId is not { } space || requests is not { } active || disposed)
        {
            return (false, null);
        }

        if (waiting.FirstOrDefault(call => call.Id == id) is not { Kind: "approval" } call
            || decided.ContainsKey(id)
            || !answering.Add(id))
        {
            return (false, null);
        }

        var token = active.Token;
        var epoch = generation;
        problems.Remove(id);
        ShowWaiting();
        Publish();

        try
        {
            await api.DecideToolCall(space, id, approve, cancellationToken: token);

            if (epoch != generation || token.IsCancellationRequested)
            {
                return (true, null);
            }

            decided[id] = approve ? "Approved" : "Denied";
            selected.Remove(id);
            return (true, null);
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Answering tool call {ToolCallId} was canceled", id);
            return (false, null);
        }
        catch (DroverApiException exception) when (exception.StatusCode is HttpStatusCode.Conflict)
        {
            logger.LogInformation(exception, "Tool call {ToolCallId} was answered already", id);

            if (epoch != generation)
            {
                return (false, null);
            }

            var found = await ReadDecision(space, call, exception.Message, token);

            if (epoch != generation)
            {
                return (false, null);
            }

            decided[id] = found.Label;
            selected.Remove(id);
            return (false, found.Elsewhere);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (epoch != generation || token.IsCancellationRequested)
            {
                return (false, null);
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ActivityViewModel));
            problems[id] = Failures.Sentence(exception);
            return (false, null);
        }
        finally
        {
            if (epoch == generation)
            {
                answering.Remove(id);
            }
        }
    }

    private async Task<(string Label, ActivityElsewhere Elsewhere)> ReadDecision(
        Guid space,
        WaitingOnCaller call,
        string fallback,
        CancellationToken token)
    {
        try
        {
            var events = await api.ListToolEvents(space, call.ThreadId, [call.RootRunId], token);
            token.ThrowIfCancellationRequested();

            for (var index = events.Count - 1; index >= 0; index--)
            {
                var stored = events[index];

                if (stored.Type is not (RunEventTypes.ToolApproved or RunEventTypes.ToolDenied))
                {
                    continue;
                }

                var payload = RunEventTypes.Read<ToolDecided>(stored);

                if (payload.ToolCallId != call.Id)
                {
                    continue;
                }

                var approved = stored.Type == RunEventTypes.ToolApproved;
                var label = approved ? "Approved" : "Denied";
                return (label, new ActivityElsewhere(approved, Person(payload.DecidedByUserId)));
            }
        }
        catch (OperationCanceledException exception) when (token.IsCancellationRequested)
        {
            logger.LogDebug(exception, "Reading the decision on tool call {ToolCallId} was canceled", call.Id);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogDebug(exception, "The decision on tool call {ToolCallId} could not be read", call.Id);
        }

        return (fallback, new ActivityElsewhere(null, "another person"));
    }

    private string Person(Guid userId) =>
        session.Current is { } current && current.UserId == userId && current.DisplayName.Length > 0
            ? current.DisplayName
            : "another person";

    private string? ParentName(Guid botId) =>
        bots.TryGetValue(botId, out var bot)
        && bot.ParentBotId is { } parent
        && bots.TryGetValue(parent, out var parentBot)
            ? parentBot.Name
            : null;

    private string StartedWords(RunRow row)
    {
        if (row.Started == "schedule")
        {
            if (row.ScheduleId is { } id && schedules.TryGetValue(id, out var schedule) && schedule.Trigger == "call")
            {
                return ActivityWords.Started("call");
            }

            var name = row.ScheduleId is { } scheduleId && schedules.TryGetValue(scheduleId, out var found)
                ? RoutineWords.Sentence(found)
                : null;
            return ActivityWords.Started("schedule", name);
        }

        return row.Started == "delegation"
            ? ActivityWords.Started("delegation", handedBy: ParentName(row.BotId))
            : ActivityWords.Started(row.Started);
    }

    private ActivityRunRow PresentRun(RunRow row)
    {
        var outcome = ActivityWords.Outcome(row.Status, row.Error?.Message);
        var started = StartedWords(row);
        var line = ActivityWords.Line(row.BotName, started, row.Asked);
        var moment = row.StartedAt is { } at ? ScheduleWords.Moment(at) : string.Empty;
        return new(
            row.Id,
            outcome,
            started,
            line,
            ActivityWords.Timing(moment, Took(row)),
            ActivityWords.RunName(outcome, line),
            Addresses.Conversation(row.ThreadId));
    }

    private ActivityWaitingRow PresentWaiting(WaitingOnCaller call)
    {
        var sentence = Sentence(call);
        var answered = decided.TryGetValue(call.Id, out var decision);
        var offers = call.Kind == "approval" && !answered && !answering.Contains(call.Id);
        return new(
            call.Id,
            call.Kind,
            sentence,
            call.Arguments,
            call.Since is { } at ? ScheduleWords.Moment(at) : string.Empty,
            ActivityWords.Select(sentence),
            offers,
            offers,
            call.Kind is "takeover" or "secret",
            answered ? decision : null,
            problems.GetValueOrDefault(call.Id));
    }

    private static string Sentence(WaitingOnCaller call) => call.Kind switch
    {
        "takeover" => ActivityWords.Takeover(call.BotName),
        "secret" => ActivityWords.Secret(call.BotName),
        _ => ActivityWords.Approval(call.BotName, Ask(call)),
    };

    private static string Ask(WaitingOnCaller call) =>
        new ToolCallView(
            call.Id,
            call.ToolName,
            call.ToolTitle ?? call.ToolName,
            call.Arguments,
            "ask",
            "awaiting_approval").ToCard().Request;

    private static TimeSpan? Took(RunRow row) =>
        row is { StartedAt: { } started, FinishedAt: { } finished } && finished >= started ? finished - started : null;

    private bool Stopped(int epoch, CancellationToken token) =>
        disposed || epoch != generation || token.IsCancellationRequested;

    private static int PlaceOrder(WaitingOnCaller left, WaitingOnCaller right)
    {
        var since = (left.Since ?? DateTimeOffset.MinValue).CompareTo(right.Since ?? DateTimeOffset.MinValue);
        return since != 0 ? since : left.Id.CompareTo(right.Id);
    }

    private void ShowRuns()
    {
        presentedRuns = [.. runs.Select(PresentRun)];
        runWindow.Show(presentedRuns);
    }

    private void ShowWaiting()
    {
        presentedWaiting = [.. waiting.Select(PresentWaiting)];
        waitingWindow.Show(presentedWaiting);
    }

    private CancellationToken Start()
    {
        CancelRequests();
        requests = new CancellationTokenSource();
        generation++;
        return requests.Token;
    }

    private void CancelRequests()
    {
        if (requests is not { } active)
        {
            return;
        }

        requests = null;
        active.Cancel();
        active.Dispose();
    }

    private void Publish() => OnPropertyChanged(string.Empty);

    #endregion
}
