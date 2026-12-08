namespace Drover.Domain.Bots;

public enum RoutineDeliveryOutcome
{
    Started,
    Filtered,
    RateLimited,
    Capped,
    Repeated,
    Refused,
}


/// <summary>A verified attempt to deliver a call to a routine.</summary>
public sealed class RoutineDelivery : ISpaceOwned
{
    #region Constants

    public const int MaxEventKindLength = 128;

    public const int MaxRowsPerRoutine = 1_000;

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

    public RoutineDeliveryOutcome Outcome { get; set; }

    #endregion
}
