namespace Drover.Domain.Policy;

/// <summary>
/// The effective limits on calls to a space's routines: the largest body one call may hold, and the most calls that may
/// start one routine in an hour. <see cref="int.MaxValue"/> is no limit.
/// </summary>
public sealed record CallLimits(int MaxBodyBytes, int MaxPerRoutinePerHour, int MaxPerRoutinePerDay)
{
    #region Public Methods

    public int DailyCap(int? routineLimit) => Math.Min(MaxPerRoutinePerDay, routineLimit ?? int.MaxValue);

    #endregion
}
