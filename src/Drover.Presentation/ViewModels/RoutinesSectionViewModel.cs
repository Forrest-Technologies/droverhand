namespace Drover.Presentation.ViewModels;

/// <summary>
/// The Routines section of the bot editor. Its job: decide what this bot does on its own and when, and check that
/// it did.
/// </summary>
public sealed class RoutinesSectionViewModel(BotEditorViewModel editor, DroverApi api, SessionState session, ILogger logger)
{
    #region Private Fields

    private const string DailyReviewMode = "daily_review";

    private static readonly TimeSpan checkPause = TimeSpan.FromMilliseconds(300);

    private const string TimeTrigger = "time";

    private const string CallTrigger = "call";

    private static readonly ChoiceOption[] starts =
    [
        new(TimeTrigger, "At set times"),
        new(CallTrigger, "When called from another system"),
    ];

    private static readonly ChoiceOption[] threadModes =
    [
        new("same_thread", "The main conversation"),
        new("only_when_needed", "Only when needed"),
    ];

    private readonly Dictionary<Guid, string> rowProblems = [];

    private readonly Dictionary<Guid, string> started = [];

    private readonly Dictionary<Guid, RoutineRowViewModel> rows = [];

    private bool editedEnabled;

    private int checks;

    private Task? zonesLoading;

    private (Guid? Id, int Ticket) focusRun;

    private RoutineFocus? focus;

    #endregion

    #region Properties

    public static string LoadingRoutines => "Loading the routines.";

    public static string StartsLabel => "What starts it";

    public static IReadOnlyList<ChoiceOption> Starts => starts;

    public static string CalledHint => "Saving it gives you an address and a secret for the other system to call.";

    public static string CallsOff => "Routines started by a call are turned off on this server.";

    public static string SecretTitle => "Keep this secret";

    public static string SecretWords => "The secret is shown once. DroverHand keeps only a fingerprint of it.";

    public static string AddressLabel => "Address";

    public static string SecretLabel => "Secret";

    public static string CopyAddress => "Copy address";

    public static string CopySecret => "Copy secret";

    public static string SecretDone => "Done";

    public static string LeaveSecretWords => "Close without copying the secret? It is not shown again. You can replace it later.";

    public static string GoBack => "Go back";

    public static string LeaveWithoutCopying => "Close without copying";

    public static string ReplaceTitle => "Replace the secret?";

    public static string ReplaceWords => "The current secret stops working at once.";

    public static string ReplaceConfirm => "Replace";

    public static string ListName => "Routines";

    public static string WhereLabel => "Where it answers";

    public static IReadOnlyList<ChoiceOption> ThreadModes => threadModes;

    public static string QuietHint => "Tell the bot what to report. Failures and approval requests still show.";

    public static string SavedOff => "Starts off. Try it with Run once.";

    public static string Cancel => "Cancel";

    public static string AddRoutine => "Add a routine";

    public static string AddReviewLabel => "Add a daily review";

    public static string ReviewHint =>
        "Checks your recent private chat for suggestions. Failures also appear.";

    public static string RunTitle => "Run this routine as you";

    public static string DoNotRun => "Do not run it";

    public static string RunConfirm => "Run it once now";

    public static string RemoveTitle => "Remove this routine";

    public static string RemoveWords => "Its past conversations stay.";

    public static string KeepRoutine => "Keep routine";

    public static string RemoveRoutine => "Remove routine";

    public bool Loading => editor.Schedules is null;

    /// <summary>The routines, the ones that are on first, then by when each runs next, then as the server gave them.</summary>
    public IReadOnlyList<BotScheduleResponse> Schedules => Ordered(editor.Schedules ?? []);

    /// <summary>Owners and admins change routines. Everyone else reads them.</summary>
    public bool CanChange => session.Space?.Role is "owner" or "admin";

    public bool Editing { get; private set; }

    public Guid? EditedId { get; private set; }

    public string Prompt { get; set; } = string.Empty;

    public RoutineWhen When { get; private set; } = RoutineWhen.Start;

    public string TimeZone { get; private set; } = string.Empty;

    public string ThreadMode { get; set; } = "same_thread";

    /// <summary>What starts the routine being written: "time" or "call".</summary>
    public string Trigger { get; private set; } = TimeTrigger;

    public bool IsCalled => Trigger == CallTrigger;

    /// <summary>The choice of what starts it is offered for every routine but a daily review, which runs at a time.</summary>
    public bool StartsShown => !IsDailyReview;

    /// <summary>Said in the form when a call is chosen on a server that does not take them.</summary>
    public string? CallsOffWords => IsCalled && editor.RoutineOptions is { AllowCalls: false } ? CallsOff : null;

    /// <summary>The address and secret of a routine started by a call, shown once after it is saved or its secret replaced.</summary>
    public RoutineSecret? Revealed { get; private set; }

    /// <summary>True once the secret was copied, so the dialog closes without asking.</summary>
    public bool SecretCopied { get; private set; }

    /// <summary>True while the dialog asks whether to close without copying the secret.</summary>
    public bool AskingToLeaveSecret { get; private set; }

    public bool ConfirmingReplace { get; private set; }

    /// <summary>The routine whose secret the person is asked about replacing.</summary>
    public BotScheduleResponse? Replacing { get; private set; }

    public bool IsDailyReview => ThreadMode == DailyReviewMode;

    public bool QuietHintShown => ThreadMode == "only_when_needed";

    public bool Busy { get; private set; }

    public string? Refusal { get; private set; }

    public IReadOnlyList<DateTimeOffset>? Next { get; private set; }

    /// <summary>Said when the server could not be asked to check the time, in place of waiting for an answer that will not come.</summary>
    public string? CheckFailure { get; private set; }

    /// <summary>What to show under the fields as a problem: the server's refusal, or that it could not be asked.</summary>
    public string? WhenProblem => Refusal ?? (When.Rhythm is RoutineRhythm.Custom ? null : CheckFailure);

    /// <summary>The time zones the server offers, or null until it has answered or when it could not.</summary>
    public IReadOnlyList<TimeZoneChoice>? TimeZones { get; private set; }

    /// <summary>True when the list of time zones could not be loaded, so the zone is typed instead.</summary>
    public bool TimeZonesFailed { get; private set; }

    public bool ZonePickerOpen { get; private set; }

    public string ZoneQuery { get; private set; } = string.Empty;

    /// <summary>The chosen zone as the button says it: "Europe/Berlin, UTC+1".</summary>
    public string ZoneButton => TimeZoneWords.Label(TimeZone, TimeZones);

    /// <summary>The device's own zone, when the server offers it and it matches what was searched for. It is listed first.</summary>
    public TimeZoneChoice? DeviceZone =>
        TimeZones is { } all ? TimeZoneWords.Search(all, ZoneQuery).FirstOrDefault(zone => zone.Id == RoutineWhenFields.LocalTimeZone) : null;

    /// <summary>The zones that match what was searched for, but for the device's, which is listed apart.</summary>
    public IReadOnlyList<TimeZoneChoice> OtherZones =>
        TimeZones is { } all ? [.. TimeZoneWords.Search(all, ZoneQuery).Where(zone => zone.Id != DeviceZone?.Id)] : [];

    public string? FormProblem { get; private set; }

    public string? Announcement { get; private set; }

    public bool ConfirmingRun { get; private set; }

    public bool Confirming { get; private set; }

    /// <summary>The routine the person is asked to read before running it as their own.</summary>
    public BotScheduleResponse? Running { get; private set; }

    /// <summary>The routine the person is asked about removing.</summary>
    public BotScheduleResponse? Removing { get; private set; }

    /// <summary>Said when there is no routine and none is being written, or null when something else is shown.</summary>
    public string? EmptyWords => (Schedules.Count, Editing, CanChange) switch
    {
        ( > 0, _, _) or (_, true, _) => null,
        (_, _, true) => $"A routine is a prompt {BotName} is sent on its own, at the times you choose.",
        _ => $"{BotName} has no routines. Owners and admins of this space add them.",
    };

    public bool AddShown => !Editing && CanChange;

    public string FormLegend => (IsDailyReview, EditedId is null) switch
    {
        (true, true) => "New daily review",
        (true, false) => "Change daily review",
        (false, true) => "New routine",
        _ => "Change routine",
    };

    public string PromptLabel => $"What to ask {BotName}";

    public bool SavedOffShown => EditedId is null;

    /// <summary>Whether saving would leave the routine on: a new one is saved off, an edited one keeps its state.</summary>
    public bool SavesOn => EditedId is not null && editedEnabled;

    public string SaveLabel => EditedId is null
        ? IsDailyReview ? "Add daily review" : "Add routine"
        : IsDailyReview ? "Save daily review" : "Save routine";

    public string Reads => RoutineWhenFields.Reads(When, TimeZone, Refusal, Next, CheckFailure);

    public string RunWords => Running is { } shown
        ? $"{RoutineWords.Sentence(shown)}. {BotName} is sent this, in a conversation of yours:"
        : string.Empty;

    public string RemovingWords => Removing is { } shown ? $"{RoutineWords.Sentence(shown)}: {RoutineWords.FirstLine(shown.Prompt)}" : string.Empty;

    public string ReplacingWords => Replacing is { } shown ? $"{RoutineWords.Sentence(shown)}: {RoutineWords.FirstLine(shown.Prompt)}" : string.Empty;

    private string BotName => editor.Saved!.Name;

    private RoutineFocus AddFocus => IsDailyReview ? RoutineFocus.AddReview : RoutineFocus.Add;

    #endregion

    #region Public Methods

    /// <summary>The row of one routine, kept from one change to the next, so what a person opened in it stays open.</summary>
    public RoutineRowViewModel Row(BotScheduleResponse schedule)
    {
        if (!rows.TryGetValue(schedule.Id, out var row))
        {
            row = new() { Routine = RoutineWords.Item(schedule, BotName), BotName = BotName };
            rows[schedule.Id] = row;
        }

        row.Routine = RoutineWords.Item(schedule, BotName);
        row.BotName = BotName;
        row.BotPaused = editor.IsPaused;
        row.CanChange = CanChange;
        row.CanRewrite = schedule.OwnerUserId == session.Current?.UserId;
        row.Busy = Busy;
        row.Problem = rowProblems.GetValueOrDefault(schedule.Id);
        row.StartedHref = started.GetValueOrDefault(schedule.Id);
        row.FocusAfterRun = schedule.Id == focusRun.Id ? focusRun.Ticket : 0;
        row.Address = schedule.CallPath is { Length: > 0 } path ? api.RoutineCallAddress(path) : null;
        return row;
    }

    /// <summary>Where the focus should move now, once: the form that opened, or the add area that came back.</summary>
    public RoutineFocus? TakeFocus()
    {
        var wanted = (focus, Editing) switch
        {
            (RoutineFocus.Form, true) or (RoutineFocus.Add or RoutineFocus.AddReview, false) => focus,
            _ => null,
        };

        if (wanted is not null)
        {
            focus = null;
        }

        return wanted;
    }

    public void Add() => Open(null, false, string.Empty, RoutineWhen.Start, RoutineWhenFields.LocalTimeZone, "same_thread", TimeTrigger);

    public void AddReview() => Open(
        null,
        false,
        "Review our recent conversation and suggest one useful next step, if there is one.",
        RoutineWhen.Start with { Rhythm = RoutineRhythm.EveryDay },
        RoutineWhenFields.LocalTimeZone,
        DailyReviewMode,
        TimeTrigger);

    public void Edit(BotScheduleResponse schedule)
    {
        var mode = schedule.ThreadMode == "new_thread" ? "same_thread" : schedule.ThreadMode;
        var called = RoutineWords.IsCalled(schedule);
        Open(
            schedule.Id,
            schedule.Enabled,
            schedule.Prompt,
            called ? RoutineWhen.Start : RoutineWords.Read(schedule.Cron),
            called ? RoutineWhenFields.LocalTimeZone : schedule.TimeZone,
            mode,
            called ? CallTrigger : TimeTrigger);
    }

    /// <summary>Chooses what starts the routine. Choosing a time checks the time the fields hold.</summary>
    public Task ChooseTrigger(string value)
    {
        if (value == Trigger || starts.All(option => option.Value != value))
        {
            return Task.CompletedTask;
        }

        (Trigger, FormProblem) = (value, null);
        return IsCalled ? Notified() : CheckTime();
    }

    public void CancelForm()
    {
        (Editing, focus) = (false, AddFocus);
        editor.Notify();
    }

    public Task ChangeWhen(RoutineWhen chosen)
    {
        When = chosen;
        return CheckTime();
    }

    /// <summary>
    /// Takes the list of time zones from the server, once. A list that could not be loaded is asked for again the next
    /// time a form opens, and meanwhile the zone is typed.
    /// </summary>
    public Task LoadTimeZones()
    {
        if (TimeZones is not null)
        {
            return Task.CompletedTask;
        }

        return zonesLoading is { IsCompleted: false } running ? running : zonesLoading = FetchTimeZones();
    }

    public void OpenZonePicker()
    {
        (ZonePickerOpen, ZoneQuery) = (true, string.Empty);
        editor.Notify();
    }

    public void SetZonePickerOpen(bool value)
    {
        ZonePickerOpen = value;
        editor.Notify();
    }

    public void SearchZones(string text)
    {
        ZoneQuery = text;
        editor.Notify();
    }

    /// <summary>
    /// Takes a zone. With the server's list, only one of its names is taken; without it, whatever is typed, and the
    /// check says if the server does not know it.
    /// </summary>
    public Task ChooseTimeZone(string zone)
    {
        ZonePickerOpen = false;

        if (zone == TimeZone || (TimeZones is { } known && !known.Any(choice => choice.Id == zone)))
        {
            editor.Notify();
            return Task.CompletedTask;
        }

        TimeZone = zone;
        return CheckTime();
    }

    /// <summary>
    /// Asks the server what saving the time would come to, once typing pauses, so an expression is explained or
    /// refused before it is saved. An answer for a time that has changed since is dropped.
    /// </summary>
    public async Task CheckTime()
    {
        (Refusal, Next, CheckFailure) = (null, null, null);
        editor.Notify();
        var asked = ++checks;
        await Task.Delay(checkPause);

        if (asked != checks || RoutineWords.Cron(When) is not { } cron)
        {
            return;
        }

        try
        {
            var check = await api.CheckBotSchedule(editor.SpaceId, editor.BotId, new ScheduleCheckBody(cron, TimeZone.Trim(), EditedId, SavesOn));

            if (asked == checks)
            {
                (Refusal, Next) = (check.Problem, check.Next);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesSectionViewModel));

            if (asked == checks)
            {
                CheckFailure = $"DroverHand could not check this time. {Failures.Sentence(exception, "Check that the server is running.")}";
            }
        }

        editor.Notify();
    }

    // A new routine is saved off: the person tries it once, then turns it on.
    public async Task Save()
    {
        FormProblem = (string.IsNullOrWhiteSpace(Prompt), IsCalled, RoutineWords.Cron(When)) switch
        {
            (true, _, _) => $"Write what to ask {BotName}.",
            (_, true, _) => CallsOffWords,
            (_, _, null) => "Finish choosing when it runs.",
            _ => null,
        };

        if (FormProblem is not null)
        {
            editor.Notify();
            return;
        }

        var body = IsCalled
            ? new BotScheduleBody(null, null, Prompt, ThreadMode, SavesOn, CallTrigger)
            : new BotScheduleBody(RoutineWords.Cron(When), TimeZone.Trim(), Prompt, ThreadMode, SavesOn, TimeTrigger);
        FormProblem = await Send(async () =>
        {
            var saved = EditedId is { } id
                ? await api.UpdateBotSchedule(editor.SpaceId, editor.BotId, id, body)
                : await api.CreateBotSchedule(editor.SpaceId, editor.BotId, body);
            Announcement = (EditedId is null, saved.CallSecret is not null) switch
            {
                (true, true) => $"Routine added, turned off: {RoutineWords.Sentence(saved)}. Copy its secret now: it is shown once.",
                (true, false) => $"Routine added, turned off: {RoutineWords.Sentence(saved)}. Run it once to try it, then turn it on.",
                (false, true) => $"Routine saved: {RoutineWords.Sentence(saved)}. Copy its new secret now: it is shown once.",
                _ => $"Routine saved: {RoutineWords.Sentence(saved)}.",
            };
            (Editing, focus) = (false, AddFocus);
            Reveal(saved);
            return Replace(saved);
        });
        editor.Notify();
    }

    public async Task TurnOn(BotScheduleResponse schedule, bool on)
    {
        var body = RoutineWords.IsCalled(schedule)
            ? new BotScheduleBody(null, null, schedule.Prompt, schedule.ThreadMode, on, CallTrigger)
            : new BotScheduleBody(schedule.Cron, schedule.TimeZone, schedule.Prompt, schedule.ThreadMode, on, TimeTrigger);
        rowProblems.Remove(schedule.Id);

        if (await Send(async () =>
            {
                var saved = await api.UpdateBotSchedule(editor.SpaceId, editor.BotId, schedule.Id, body);
                Announcement = $"{RoutineWords.Sentence(saved)} is {(saved.Enabled ? "on" : "off")}.";
                return Replace(saved);
            }) is { } problem)
        {
            rowProblems[schedule.Id] = problem;
        }

        editor.Notify();
    }

    /// <summary>
    /// The owner runs their own routine at once. Anyone else first reads the whole prompt they are about to send as
    /// their own message, since they did not write it.
    /// </summary>
    public Task AskToRunOnce(BotScheduleResponse schedule)
    {
        if (schedule.OwnerUserId == session.Current?.UserId)
        {
            return RunOnce(schedule);
        }

        (Running, ConfirmingRun) = (schedule, true);
        editor.Notify();
        return Task.CompletedTask;
    }

    public void SetConfirmingRun(bool value)
    {
        ConfirmingRun = value;
        editor.Notify();
    }

    public async Task RunConfirmed()
    {
        ConfirmingRun = false;

        if (Running is { } schedule)
        {
            Running = null;
            await RunOnce(schedule);

            // The dialog hands focus back to "Run once now", which is disabled while the run is asked for, so the
            // row moves it on once the answer is in: to the conversation it started, or back to the button beside
            // the refusal.
            focusRun = (schedule.Id, focusRun.Ticket + 1);
        }

        editor.Notify();
    }

    public void AskToRemove(BotScheduleResponse schedule)
    {
        (Removing, Confirming) = (schedule, true);
        editor.Notify();
    }

    public void SetConfirming(bool value)
    {
        Confirming = value;
        editor.Notify();
    }

    public async Task Remove()
    {
        if (Removing is not { } schedule)
        {
            return;
        }

        Confirming = false;

        if (await Send(async () =>
            {
                await api.RemoveBotSchedule(editor.SpaceId, editor.BotId, schedule.Id);
                Announcement = $"Routine removed: {RoutineWords.Sentence(schedule)}.";
                Editing = Editing && EditedId != schedule.Id;
                focus = RoutineFocus.Add;
                return [.. Schedules.Where(other => other.Id != schedule.Id)];
            }) is { } problem)
        {
            rowProblems[schedule.Id] = problem;
        }

        Removing = null;
        editor.Notify();
    }

    public void AskToReplaceSecret(BotScheduleResponse schedule)
    {
        (Replacing, ConfirmingReplace) = (schedule, true);
        editor.Notify();
    }

    public void SetConfirmingReplace(bool value)
    {
        ConfirmingReplace = value;
        editor.Notify();
    }

    /// <summary>Makes a new secret for the routine. The old one stops working at once, and the new one is shown once.</summary>
    public async Task ReplaceSecret()
    {
        if (Replacing is not { } schedule)
        {
            return;
        }

        ConfirmingReplace = false;
        rowProblems.Remove(schedule.Id);

        if (await Send(async () =>
            {
                var saved = await api.ReplaceRoutineCallSecret(editor.SpaceId, editor.BotId, schedule.Id);
                Announcement = "Secret replaced. The old one no longer works. Copy the new one now: it is shown once.";
                Reveal(saved);
                return Replace(saved);
            }) is { } problem)
        {
            rowProblems[schedule.Id] = problem;
        }

        Replacing = null;
        editor.Notify();
    }

    /// <summary>The secret was put on the clipboard, so the dialog may close without asking.</summary>
    public void SecretWasCopied()
    {
        SecretCopied = true;
        editor.Notify();
    }

    /// <summary>
    /// Asked before the secret's dialog closes. A secret that was copied lets it close; one that was not asks first,
    /// once, since it is never shown again. Returns whether the dialog may close.
    /// </summary>
    public bool CloseSecret()
    {
        if (Revealed is null)
        {
            return true;
        }

        if (!SecretCopied && !AskingToLeaveSecret)
        {
            AskingToLeaveSecret = true;
            editor.Notify();
            return false;
        }

        LeaveSecret();
        return true;
    }

    /// <summary>Closes the secret's dialog, copied or not.</summary>
    public void LeaveSecret()
    {
        (Revealed, SecretCopied, AskingToLeaveSecret) = (null, false, false);
        editor.Notify();
    }

    /// <summary>Back from the question to the secret, to copy it.</summary>
    public void BackToSecret()
    {
        AskingToLeaveSecret = false;
        editor.Notify();
    }

    /// <summary>The section was closed: what was being written and what it said go with it, as on the web.</summary>
    public void Reset()
    {
        rowProblems.Clear();
        started.Clear();
        rows.Clear();
        (Editing, EditedId, Prompt, When, TimeZone, ThreadMode, Busy) = (false, null, string.Empty, RoutineWhen.Start, string.Empty, "same_thread", false);
        (Refusal, Next, CheckFailure, FormProblem, Announcement, ConfirmingRun, Confirming, Running, Removing) = (null, null, null, null, null, false, false, null, null);
        (ZonePickerOpen, ZoneQuery) = (false, string.Empty);
        (focusRun, focus) = ((null, 0), null);
        (Trigger, Revealed, SecretCopied, AskingToLeaveSecret, ConfirmingReplace, Replacing) = (TimeTrigger, null, false, false, false, null);
    }

    #endregion

    #region Private Methods

    private void Open(Guid? id, bool enabled, string text, RoutineWhen chosen, string zone, string mode, string trigger)
    {
        (Editing, EditedId, editedEnabled, Prompt, When, TimeZone, ThreadMode, Trigger) = (true, id, enabled, text, chosen, zone, mode, trigger);
        (Refusal, Next, CheckFailure, FormProblem, focus) = (null, null, null, null, RoutineFocus.Form);
        (ZonePickerOpen, ZoneQuery) = (false, string.Empty);
        editor.Notify();
        _ = LoadTimeZones();
    }

    private async Task RunOnce(BotScheduleResponse schedule)
    {
        rowProblems.Remove(schedule.Id);

        if (await Send(async () =>
            {
                var run = await api.RunBotScheduleOnce(editor.SpaceId, editor.BotId, schedule.Id);
                started[schedule.Id] = Addresses.Conversation(run.ThreadId);
                Announcement = $"Started once now, as you: {RoutineWords.Sentence(schedule)}. Its row links to the conversation.";
                return null;
            }) is { } problem)
        {
            rowProblems[schedule.Id] = problem;
        }

        editor.Notify();
    }

    private Task Notified()
    {
        editor.Notify();
        return Task.CompletedTask;
    }

    // The answer that holds a secret is the only time it is seen: it goes to the dialog and never into the list.
    private void Reveal(BotScheduleResponse saved)
    {
        if (saved is { CallSecret: { } secret, CallPath: { } path })
        {
            (Revealed, SecretCopied, AskingToLeaveSecret) = (new RoutineSecret(api.RoutineCallAddress(path), secret), false, false);
        }
    }

    private IReadOnlyList<BotScheduleResponse> Replace(BotScheduleResponse saved) =>
        Ordered(Schedules.Where(schedule => schedule.Id != saved.Id).Append(saved with { CallSecret = null }));

    /// <summary>The order the server lists them in: on before off, then the soonest next run, one with no next run last, then by id.</summary>
    private static IReadOnlyList<BotScheduleResponse> Ordered(IEnumerable<BotScheduleResponse> routines) =>
        [.. routines.OrderByDescending(schedule => schedule.Enabled).ThenBy(schedule => schedule.NextRunAt is null).ThenBy(schedule => schedule.NextRunAt).ThenBy(schedule => schedule.Id)];

    private async Task FetchTimeZones()
    {
        try
        {
            TimeZones = await api.ListTimeZones();
            TimeZonesFailed = false;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesSectionViewModel));
            TimeZonesFailed = true;
        }

        editor.Notify();
    }

    /// <summary>Sends one change and passes on the routines it leaves, if any. Returns the server's sentence when it refused.</summary>
    private async Task<string?> Send(Func<Task<IReadOnlyList<BotScheduleResponse>?>> change)
    {
        Busy = true;
        editor.Notify();

        try
        {
            if (await change() is { } changed)
            {
                editor.Schedules = changed;
            }

            return null;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesSectionViewModel));
            return Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            Busy = false;
        }
    }

    #endregion
}
