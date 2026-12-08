namespace Drover.Domain.Bots;

public enum RoutineDeliveryOutcome
{
    Started,
    Filtered,
    RateLimited,
}


/// <summary>A verified signed delivery accepted by one call routine.</summary>
public sealed class RoutineDelivery : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid ScheduleId { get; set; }

    public required string DeliveryId { get; set; }

    /// <summary>The hex SHA-256 of the signed bytes, when the delivery id is outside the signature.</summary>
    public string? SignedBodyHash { get; set; }

    public DateTimeOffset ReceivedAt { get; set; }

    public RoutineDeliveryOutcome Outcome { get; set; }

    #endregion
}
