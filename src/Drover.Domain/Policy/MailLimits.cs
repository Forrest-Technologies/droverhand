namespace Drover.Domain.Policy;

/// <summary>
/// The effective limits on email that starts a routine: the largest message one delivery may hold, the most attachments
/// it may carry, and the most email that may start one routine in a day. <see cref="int.MaxValue"/> is no limit.
/// </summary>
public sealed record MailLimits(int MaxMessageBytes, int MaxAttachments, int MaxPerRoutinePerDay)
{
    #region Public Methods

    public int DailyCap(int? routineLimit) => Math.Min(MaxPerRoutinePerDay, routineLimit ?? int.MaxValue);

    #endregion
}
