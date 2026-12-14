namespace Drover.Contracts.Connectors;

/// <summary>One operator-approved test call. The receiving device must independently approve the participant.</summary>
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
    public override string ToString() => nameof(CellularOffer);
}
