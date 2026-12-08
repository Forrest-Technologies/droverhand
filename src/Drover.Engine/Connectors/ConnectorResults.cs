namespace Drover.Engine.Connectors;

/// <summary>Result of creating a one-time pairing code for a person's computer.</summary>
public sealed record CreatePairingResult(ConnectorPairingResponse? Pairing, string? Problem)
{
    public static CreatePairingResult Created(ConnectorPairingResponse pairing) => new(pairing, null);

    public static CreatePairingResult Refused(string problem) => new(null, problem);
}


/// <summary>Identity and display details for a freshly paired connector, used to issue its bearer credential.</summary>
public sealed record PairedConnector(
    Guid SpaceId,
    Guid UserId,
    Guid ConnectorId,
    Guid CredentialStamp,
    string ConnectorName,
    string AccountName,
    string SpaceName);


/// <summary>Outcome of exchanging a one-time pairing code.</summary>
public enum PairConnectorOutcome
{
    Paired,
    Unauthorized,
    Invalid,
    Refused,
}


/// <summary>Result of <see cref="ConnectorService.Pair"/>.</summary>
public sealed record PairConnectorResult(PairConnectorOutcome Outcome, PairedConnector? Connector, string? Problem)
{
    public static PairConnectorResult Paired(PairedConnector connector) =>
        new(PairConnectorOutcome.Paired, connector, null);

    public static PairConnectorResult Unauthorized() =>
        new(PairConnectorOutcome.Unauthorized, null, null);

    public static PairConnectorResult Invalid(string problem) =>
        new(PairConnectorOutcome.Invalid, null, problem);

    public static PairConnectorResult Refused(string problem) =>
        new(PairConnectorOutcome.Refused, null, problem);
}


/// <summary>Outcome of reporting a connector's state.</summary>
public enum UpdateConnectorStateOutcome
{
    Updated,
    Unauthorized,
    Invalid,
}


/// <summary>Result of <see cref="ConnectorService.UpdateState"/>.</summary>
public sealed record UpdateConnectorStateResult(UpdateConnectorStateOutcome Outcome, string? Problem)
{
    public static UpdateConnectorStateResult Updated() => new(UpdateConnectorStateOutcome.Updated, null);

    public static UpdateConnectorStateResult Unauthorized() => new(UpdateConnectorStateOutcome.Unauthorized, null);

    public static UpdateConnectorStateResult Invalid(string problem) => new(UpdateConnectorStateOutcome.Invalid, problem);
}
