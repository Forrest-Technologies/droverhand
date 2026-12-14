namespace Drover.Contracts.Connectors;

/// <summary>One short-lived call bound to an authorized device and its current build.</summary>
public sealed record CellularOffer(
    Guid RequestId,
    Guid ConnectorId,
    Guid SpaceId,
    Guid ConnectionId,
    string Model,
    string Voice,
    string Destination,
    string VerifiedBuild,
    DateTimeOffset ExpiresAt)
{
    public bool FromBot { get; init; }

    public override string ToString() => nameof(CellularOffer);
}
