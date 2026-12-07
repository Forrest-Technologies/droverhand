namespace Drover.Presentation.ViewModels.Chat;

/// <summary>Where a message a bot wrote on its own stands for the person it was written to.</summary>
public enum OutreachPhase
{
    /// <summary>The person has not put it down. The feedback chips are offered, and the dismissal chips where they apply.</summary>
    Open,

    /// <summary>An answer is on its way. The chips are disabled.</summary>
    Sending,

    /// <summary>The answer was not saved. The chips are back, with the reason.</summary>
    CouldNotSave,

    /// <summary>The person put the message down. It will not be raised again until its words change.</summary>
    PutDown,

    /// <summary>The person asked not to hear about the message's topic again.</summary>
    Muted,
}

/// <summary>
/// The quiet row under a message a bot wrote on its own: a small "On its own" label, two chips for whether it was
/// useful, and for an open loop two more to put it down. A prepared draft also offers a way to its approval card. It is
/// made from what the server stored for the message and kept current from the answer routes. A sample calls no server.
/// </summary>
public sealed class OutreachCardViewModel : ObservableObject
{
    #region Private Fields

    /// <summary>The small label every message a bot wrote on its own carries.</summary>
    public const string OnItsOwn = "On its own";

    /// <summary>The kind of message the bot raised about something still open.</summary>
    public const string OpenLoopKind = "open_loop";

    /// <summary>The kind of message that carries a prepared draft.</summary>
    public const string DraftReadyKind = "draft_ready";

    public const string ReviewApprovalLabel = "Open side chat";

    /// <summary>The answer a person gives when a message was worth it.</summary>
    public const string UsefulAnswer = "useful";

    /// <summary>The answer a person gives when they want fewer messages like it.</summary>
    public const string LessOfThisAnswer = "less_of_this";

    /// <summary>The line a message that was put down collapses to.</summary>
    public const string PutDownLine = "Not raised again unless it changes";

    /// <summary>The line a message whose topic was muted collapses to.</summary>
    public const string MutedLine = "You will not hear about this topic again";

    /// <summary>The line said when the answer is on its way.</summary>
    public const string SendingCaption = "Saving your answer.";

    private readonly DroverApi? api;

    private readonly ILogger logger = Microsoft.Extensions.Logging.Abstractions.NullLogger.Instance;

    private readonly Guid spaceId;

    private readonly Guid botId;

    private readonly Guid threadId;

    private readonly Guid messageId;

    private OutreachApprovalResponse? approval;

    private bool deciding;

    private string? approvalProblem;

    private OutreachPhase phase;

    private string? feedback;

    private string? problem;

    private string? announcement;

    #endregion

    #region Constructors

    public OutreachCardViewModel(
        DroverApi api, Guid spaceId, Guid botId, Guid threadId, Guid messageId, OutreachResponse stored, ILogger logger)
    {
        this.api = api;
        this.logger = logger;
        this.spaceId = spaceId;
        this.botId = botId;
        this.threadId = threadId;
        this.messageId = messageId;
        Kind = stored.Kind;
        DraftThreadId = stored.DraftThreadId;
        phase = stored.State == "dismissed" ? OutreachPhase.PutDown : OutreachPhase.Open;
        feedback = stored.Feedback;
        approval = stored.Approval;
    }

    private OutreachCardViewModel(
        OutreachPhase phase, string kind, string? feedback, Guid botId, Guid? draftThreadId, string? problem)
    {
        this.phase = phase;
        Kind = kind;
        this.feedback = feedback;
        this.botId = botId;
        DraftThreadId = draftThreadId;
        this.problem = problem;
    }

    #endregion

    #region Properties

    /// <summary>The kind the bot gave the message: heads_up, prep, draft_ready, open_loop, idea or morning_brief.</summary>
    public string Kind { get; }

    /// <summary>The conversation that holds the approval card for a prepared draft. Null on every other kind.</summary>
    public Guid? DraftThreadId { get; }

    public OutreachPhase Phase => phase;

    public string? ApprovalState => (approval?.State, deciding) switch
    {
        ("pending", true) => "Saving decision…",
        ("pending", false) => "Waiting for you",
        ("approved", _) => "Approved",
        ("denied", _) => "Denied",
        ("closed", _) => "Approval closed",
        _ => null,
    };

    public string? ApprovalArguments => approval?.Arguments;

    public bool ShowsDecisions => approval?.State == "pending";

    public bool CanDecide => ShowsDecisions && !deciding;

    public string? ApprovalProblem => approvalProblem;

    public string Label => OnItsOwn;

    public string UsefulLabel => "Useful";

    public string LessOfThisLabel => "Less of this";

    public string NotNowLabel => "Not now";

    public string StopRemindingLabel => "Stop reminders";

    /// <summary>Where the approval card for a prepared draft opens.</summary>
    public string? DraftAddress => DraftThreadId is { } draft ? Addresses.SideChat(botId, draft) : null;

    public bool ShowsOpenDraft => DraftThreadId is not null && phase is not (OutreachPhase.PutDown or OutreachPhase.Muted);

    /// <summary>The chips are offered until the person puts the message down.</summary>
    public bool ShowsChips => phase is OutreachPhase.Open or OutreachPhase.Sending or OutreachPhase.CouldNotSave;

    /// <summary>Not now and Stop reminding me are offered on a message about something still open.</summary>
    public bool ShowsDismissals => ShowsChips && Kind == OpenLoopKind;

    public bool ChipsEnabled => phase is not OutreachPhase.Sending;

    public bool IsUseful => feedback == UsefulAnswer;

    public bool IsLessOfThis => feedback == LessOfThisAnswer;

    /// <summary>What a screen reader hears for the Useful chip.</summary>
    public string UsefulName => IsUseful ? "Useful, chosen. Press to take it back" : "Mark this message useful";

    /// <summary>What a screen reader hears for the Less of this chip.</summary>
    public string LessOfThisName =>
        IsLessOfThis ? "Less of this, chosen. Press to take it back" : "Ask for fewer messages like this";

    /// <summary>What a screen reader hears for the Not now chip.</summary>
    public string NotNowName => "Not now: do not raise this again unless it changes";

    /// <summary>What a screen reader hears for the Stop reminding me chip.</summary>
    public string StopRemindingName => "Stop reminding me about this topic";

    /// <summary>The one line a put down message collapses to. Null while the chips show.</summary>
    public string? Line => phase switch
    {
        OutreachPhase.PutDown => PutDownLine,
        OutreachPhase.Muted => MutedLine,
        _ => null,
    };

    /// <summary>Why the answer was not saved, while the chips are back.</summary>
    public string? Problem => phase == OutreachPhase.CouldNotSave ? problem : null;

    /// <summary>The caption under the chips while an answer is on its way.</summary>
    public string? Caption => phase == OutreachPhase.Sending ? SendingCaption : null;

    /// <summary>The new state, said once. Cleared by <see cref="Heard"/>.</summary>
    public string? Announcement => announcement;

    #endregion

    #region Public Methods

    /// <summary>A gallery sample. Presses change the row and call no server. Every value is a sample.</summary>
    public static OutreachCardViewModel Sample(
        OutreachPhase phase,
        string kind,
        string? feedback = null,
        Guid botId = default,
        Guid? draftThreadId = null,
        string? problem = null) =>
        new(phase, kind, feedback, botId, draftThreadId, problem);

    /// <summary>
    /// Shows what the server stored. A cached message cannot take back a decision or replace an answer that is on its
    /// way. A stored read is not announced.
    /// </summary>
    public void ApplyStored(OutreachResponse stored)
    {
        if (stored.Approval is { } latest && latest != approval
            && (latest.State != "pending" || approval is null or { State: "pending" }))
        {
            approval = latest;
            approvalProblem = null;
            Changed();
        }

        if (phase == OutreachPhase.Sending || phase == OutreachPhase.Muted)
        {
            return;
        }

        var next = stored.State == "dismissed" ? OutreachPhase.PutDown : OutreachPhase.Open;

        if (next == phase && stored.Feedback == feedback && problem is null)
        {
            return;
        }

        phase = next;
        feedback = stored.Feedback;
        problem = null;
        Changed();
    }

    /// <summary>Answers the same tool request shown in the side chat.</summary>
    public async Task Decide(bool approved)
    {
        if (api is null || approval is not { } request || !CanDecide)
        {
            return;
        }

        deciding = true;
        approvalProblem = null;
        Changed();
        try
        {
            await api.DecideToolCall(spaceId, request.ToolCallId, approved);
            approval = request with { State = approved ? "approved" : "denied" };
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger?.LogWarning(exception, "Could not decide outreach tool call {ToolCallId}", request.ToolCallId);
            approvalProblem = Failures.Sentence(exception, "Try answering the request again.");
        }
        finally
        {
            deciding = false;
            Changed();
        }
    }

    /// <summary>The announcement was said. It is not said again.</summary>
    public void Heard() => announcement = null;

    /// <summary>Marks the message useful, or takes that back when it already is.</summary>
    public Task Useful() => Rate(IsUseful ? null : UsefulAnswer);

    /// <summary>Asks for fewer messages like this one, or takes that back when it already is.</summary>
    public Task LessOfThis() => Rate(IsLessOfThis ? null : LessOfThisAnswer);

    /// <summary>Puts the message down: it is not raised again until its words change.</summary>
    public Task NotNow() => PutDown(stopReminding: false);

    /// <summary>Puts the message down and asks not to hear about its topic again.</summary>
    public Task StopReminding() => PutDown(stopReminding: true);

    #endregion

    #region Private Methods

    private async Task Rate(string? answer)
    {
        if (api is null)
        {
            feedback = answer;
            problem = null;
            announcement = answer switch
            {
                UsefulAnswer => "Marked useful",
                LessOfThisAnswer => "You will hear less of this",
                _ => "Answer taken back",
            };
            Changed();
            return;
        }

        if (phase == OutreachPhase.Sending)
        {
            return;
        }

        var before = phase;
        phase = OutreachPhase.Sending;
        problem = null;
        announcement = null;
        Changed();

        try
        {
            var stored = await api.GiveOutreachFeedback(spaceId, threadId, messageId, answer);
            phase = stored.State == "dismissed" ? OutreachPhase.PutDown : OutreachPhase.Open;
            feedback = stored.Feedback;
            announcement = stored.Feedback switch
            {
                UsefulAnswer => "Marked useful",
                LessOfThisAnswer => "You will hear less of this",
                _ => "Answer taken back",
            };
            Changed();
        }
        catch (OperationCanceledException canceled)
        {
            logger.LogDebug(canceled, "The person left while an answer about an outreach message was being saved");
            phase = before;
            Changed();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "An answer about an outreach message could not be saved");
            phase = OutreachPhase.CouldNotSave;
            problem = Failures.Sentence(exception);
            announcement = problem;
            Changed();
        }
    }

    private async Task PutDown(bool stopReminding)
    {
        if (api is null)
        {
            phase = stopReminding ? OutreachPhase.Muted : OutreachPhase.PutDown;
            problem = null;
            announcement = Line;
            Changed();
            return;
        }

        if (phase == OutreachPhase.Sending)
        {
            return;
        }

        var before = phase;
        phase = OutreachPhase.Sending;
        problem = null;
        announcement = null;
        Changed();

        try
        {
            await api.DismissOutreach(spaceId, threadId, messageId, stopReminding);
            phase = stopReminding ? OutreachPhase.Muted : OutreachPhase.PutDown;
            announcement = Line;
            Changed();
        }
        catch (OperationCanceledException canceled)
        {
            logger.LogDebug(canceled, "The person left while an outreach message was being put down");
            phase = before;
            Changed();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "An outreach message could not be put down");
            phase = OutreachPhase.CouldNotSave;
            problem = Failures.Sentence(exception);
            announcement = problem;
            Changed();
        }
    }

    private void Changed() => OnPropertyChanged(string.Empty);

    #endregion
}
