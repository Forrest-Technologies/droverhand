namespace Drover.Engine.Runs;

/// <summary>
/// One bounded handoff note in the target bot's main conversation for the child run's person. The child remains in
/// its delegated conversation; this is a reference pointer, not another run.
/// </summary>
public sealed class HandoffNotes(
    BotRepository bots,
    MessageRepository messages,
    RunRepository runs,
    ThreadRepository threads,
    TimeProvider time,
    ILogger<HandoffNotes> logger)
{
    #region Public Methods

    /// <summary>
    /// Appends the note when <paramref name="child"/> is terminal. The caller holds the child status transaction, so
    /// a repeated finish or a parent retry reads the existing note instead of writing a second one.
    /// </summary>
    public async Task<Message?> Append(Run child, CancellationToken cancellationToken)
    {
        if (child.ParentRunId is not { } parentId
            || child.Trigger is not RunTrigger.Delegation
            || child.Status is not (RunStatus.Completed or RunStatus.Failed or RunStatus.Cancelled))
        {
            return null;
        }

        if (await messages.FindHandoffMessage(child.Id, cancellationToken) is { } existing)
        {
            return existing;
        }

        var parent = await runs.FindRun(parentId, cancellationToken)
            ?? throw new InvalidOperationException($"The parent of child run {child.Id} was not found.");
        var asking = await bots.FindBot(parent.BotId, cancellationToken)
            ?? throw new InvalidOperationException($"The bot that began child run {child.Id} was not found.");
        var trigger = (child.TriggerMessageId is { } triggerId
            ? await messages.FindMessage(triggerId, cancellationToken)
            : null)
            ?? throw new InvalidOperationException($"The task for child run {child.Id} was not found.");

        var now = time.GetUtcNow();
        await threads.AddMainThread(child.BotId, child.PrincipalUserId, now, cancellationToken);
        var main = await threads.FindMainThread(child.BotId, child.PrincipalUserId, cancellationToken)
            ?? throw new InvalidOperationException($"The main thread for child run {child.Id} could not be made.");
        main = await threads.GetThreadForUpdate(main.Id, cancellationToken)
            ?? throw new InvalidOperationException($"The main thread for child run {child.Id} is no longer visible.");
        var (answer, answerCut) = await Answer(child, cancellationToken);
        var (task, _) = Clip(string.Join("\n", trigger.Parts.OfType<TextPart>().Select(part => part.Text)));
        var note = new Message
        {
            Role = MessageRole.Assistant,
            AuthorBotId = asking.Id,
            Parts =
            [
                new HandoffPart(
                    child.Id,
                    asking.Id,
                    asking.Name,
                    child.BotId,
                    child.ThreadId,
                    task,
                    Outcome(child.Status),
                    answer,
                    answerCut),
            ],
            CreatedAt = now,
        };
        await messages.AppendMessages(main, [note], cancellationToken);
        main.LastActivityAt = now;
        logger.LogInformation(
            "Run {RunId} wrote handoff note {MessageId} to thread {ThreadId}",
            child.Id,
            note.Id,
            main.Id);
        return note;
    }

    #endregion

    #region Private Methods

    private async Task<(string? Text, bool Cut)> Answer(Run child, CancellationToken cancellationToken)
    {
        var reply = await messages.FindFinalReplyForRun(child.ThreadId, child.Id, cancellationToken);
        var text = reply is null
            ? null
            : string.Join("\n", reply.Parts.OfType<TextPart>().Select(part => part.Text)).Trim();
        return string.IsNullOrEmpty(text) ? (null, false) : Clip(text);
    }

    private static (string Text, bool Cut) Clip(string text)
    {
        var trimmed = text.Trim();

        if (trimmed.Length <= RunService.MaxMessageLength)
        {
            return (trimmed, false);
        }

        var end = char.IsHighSurrogate(trimmed[RunService.MaxMessageLength - 1])
            ? RunService.MaxMessageLength - 1
            : RunService.MaxMessageLength;
        return (trimmed[..end], true);
    }

    private static HandoffOutcome Outcome(RunStatus status) => status switch
    {
        RunStatus.Completed => HandoffOutcome.Done,
        RunStatus.Failed => HandoffOutcome.Failed,
        _ => HandoffOutcome.Stopped,
    };

    #endregion
}
