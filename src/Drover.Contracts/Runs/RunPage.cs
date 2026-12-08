namespace Drover.Contracts.Runs;

/// <summary>
/// A page of the space's root runs the caller may see, newest first. <see cref="Next"/> is the last run's id when
/// another page can be read. Pass it as <c>after</c>.
/// </summary>
public sealed record RunPage(IReadOnlyList<RunRow> Runs, Guid? Next);

/// <summary>
/// One root run in the activity list. <see cref="Status"/> and <see cref="Started"/> are wire names: status is
/// queued, running, waiting, completed, failed, or cancelled, and started is message, schedule, delegation, or
/// initiative. <see cref="Asked"/> is the first line of the message that started the run, at most 200 characters.
/// <see cref="ScheduleId"/> is set when a routine sent that message. <see cref="WaitingForCaller"/> is true when a
/// call in the run's tree waits for this person to answer.
/// </summary>
public sealed record RunRow(
    Guid Id,
    Guid ThreadId,
    Guid BotId,
    string BotName,
    string Status,
    string? StatusReason,
    RunProblem? Error,
    string Started,
    Guid? ScheduleId,
    string? Asked,
    DateTimeOffset? StartedAt,
    DateTimeOffset? FinishedAt,
    bool WaitingForCaller);

/// <summary>
/// A page of calls waiting for the caller, oldest wait first. <see cref="Next"/> carries when the run began to wait
/// and the call id. Pass it back as <c>after</c>. A call id alone is not a time.
/// </summary>
public sealed record WaitingPage(IReadOnlyList<WaitingOnCaller> Calls, string? Next);

/// <summary>
/// A call waiting for the caller. <see cref="Arguments"/> is the stored JSON, already redacted. <see cref="Kind"/> is
/// approval, takeover, or secret. Approve and deny apply to approval only. A takeover or a secret is answered in the
/// conversation. <see cref="Since"/> is when the root run began to wait, or when the call started if that was not kept.
/// </summary>
public sealed record WaitingOnCaller(
    Guid Id,
    Guid RunId,
    Guid RootRunId,
    Guid ThreadId,
    Guid BotId,
    string BotName,
    string ToolName,
    string? ToolTitle,
    string Arguments,
    string Kind,
    DateTimeOffset? Since);
