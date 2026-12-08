namespace Drover.Domain.Bots;

public enum RoutineDeliveryOutcome
{
    Started,
    Filtered,
    RateLimited,
    Capped,
    Refused,

    /// <summary>The message came from a sender the routine does not list, so nothing was started.</summary>
    Dropped,
}


/// <summary>
/// One verified delivery. A started or filtered row is the replay key for that delivery. Refused, capped, rate
/// limited, and dropped rows are a log only, and a later try of the same delivery can still be accepted.
/// </summary>
public sealed class RoutineDelivery : ISpaceOwned
{
    #region Constants

    public const int MaxEventKindLength = 128;

    /// <summary>How many log rows one routine keeps. Replay keys are not part of this count.</summary>
    public const int MaxLogRows = 200;

    public const string KeyOutcomes = "outcome IN ('started', 'filtered')";

    public const string LogOutcomes = "outcome IN ('refused', 'capped', 'rate_limited', 'dropped')";

    #endregion

    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid ScheduleId { get; set; }

    public string? DeliveryId { get; set; }

    public string? EventKind { get; set; }

    public string? Reason { get; set; }

    public long BodyBytes { get; set; }

    public Guid? RunId { get; set; }

    /// <summary>The hex SHA-256 of the signed bytes, when the delivery id is outside the signature.</summary>
    public string? SignedBodyHash { get; set; }

    public DateTimeOffset ReceivedAt { get; set; }

    public int RepeatCount { get; set; }

    public DateTimeOffset? LastRepeatedAt { get; set; }

    public RoutineDeliveryOutcome Outcome { get; set; }

    #endregion
}
