namespace Drover.Data.Repositories;

/// <summary>
/// The lookups that match the partial unique indexes on replay keys. A query that omits the index predicate cannot
/// use the index, and a log row must not satisfy it.
/// </summary>
internal static class RoutineDeliveryKeys
{
    #region Public Methods

    internal static IQueryable<RoutineDelivery> ByDeliveryId(
        IQueryable<RoutineDelivery> deliveries, Guid spaceId, Guid scheduleId, string deliveryId) =>
        deliveries.Where(delivery => delivery.SpaceId == spaceId
            && delivery.ScheduleId == scheduleId
            && delivery.DeliveryId != null
            && delivery.DeliveryId == deliveryId
            && (delivery.Outcome == RoutineDeliveryOutcome.Started || delivery.Outcome == RoutineDeliveryOutcome.Filtered));

    internal static IQueryable<RoutineDelivery> BySignedBody(
        IQueryable<RoutineDelivery> deliveries, Guid spaceId, Guid scheduleId, string signedBodyHash) =>
        deliveries.Where(delivery => delivery.SpaceId == spaceId
            && delivery.ScheduleId == scheduleId
            && delivery.SignedBodyHash != null
            && delivery.SignedBodyHash == signedBodyHash
            && (delivery.Outcome == RoutineDeliveryOutcome.Started || delivery.Outcome == RoutineDeliveryOutcome.Filtered));

    #endregion
}
