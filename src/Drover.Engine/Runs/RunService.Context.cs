namespace Drover.Engine.Runs;

/// <summary>What clearing or restoring a conversation's context came to: the thread as it is now, or why nothing changed.</summary>
public sealed record ContextChange(MessageChangeOutcome Outcome, ChatThread? Thread = null);

/// <summary>
/// Clearing a conversation's context. The messages stay where they are for people to read; from then on no model is
/// given anything said at or before that point, so a conversation a provider refuses to read can go on. The person
/// who owns the conversation may clear it, and put the context back, while nothing works on the thread.
/// </summary>
public sealed partial class RunService
{
    #region Public Methods

    /// <summary>
    /// Sets the place the model reads from to after the last message shown. The summary and the framework's session
    /// describe what was cleared, so both are dropped.
    /// </summary>
    public Task<ContextChange> ClearContext(Guid threadId, Guid userId, CancellationToken cancellationToken) =>
        SetContext(threadId, userId, clear: true, cancellationToken);

    /// <summary>Gives the model the whole conversation again.</summary>
    public Task<ContextChange> RestoreContext(Guid threadId, Guid userId, CancellationToken cancellationToken) =>
        SetContext(threadId, userId, clear: false, cancellationToken);

    #endregion

    #region Private Methods

    private async Task<ContextChange> SetContext(Guid threadId, Guid userId, bool clear, CancellationToken cancellationToken)
    {
        ChatThread thread;

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await threads.GetThreadForUpdate(threadId, cancellationToken) is not { } found)
            {
                return new(MessageChangeOutcome.NotFound);
            }

            if (found.OwnerUserId != userId)
            {
                return new(MessageChangeOutcome.Forbidden);
            }

            if (IsHandoff(found))
            {
                return new(MessageChangeOutcome.ReadOnly);
            }

            if (await runs.FindActiveRun(found.Id, cancellationToken) is not null)
            {
                return new(MessageChangeOutcome.Busy);
            }

            thread = found;
            thread.ContextFromPosition = clear ? (await messages.GetLastPlacedMessage(thread.Id, cancellationToken))?.Position : null;
            await sessions.DeleteSession(thread.Id, thread.BotId, cancellationToken);

            if (clear)
            {
                thread.Summary = null;
                thread.SummaryThroughPosition = null;
                thread.SummaryUpdatedAt = null;
            }

            await work.Commit(cancellationToken);
        }

        TellThreadChanged(threadId, userId);
        logger.LogInformation("The context of thread {ThreadId} now starts after position {Position}", threadId, thread.ContextFromPosition);
        return new(MessageChangeOutcome.Done, thread);
    }

    /// <summary>
    /// A new version made at or before the place the context was cleared moves that place to just before it: what the
    /// person writes now is read, and what was cleared before it stays cleared.
    /// </summary>
    private static void KeepContextBefore(ChatThread thread, int position)
    {
        if (thread.ContextFromPosition >= position)
        {
            thread.ContextFromPosition = position > 1 ? position - 1 : null;
        }
    }

    /// <summary>
    /// Messages taken out of, or put back into, the part of the conversation that was cleared move the place the
    /// context starts with them, so it stays after the same message.
    /// </summary>
    private static void ShiftContext(ChatThread thread, int position, int count)
    {
        if (thread.ContextFromPosition is { } from && position <= from)
        {
            thread.ContextFromPosition = from + count > 0 ? from + count : null;
        }
    }

    #endregion
}
