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


/// <summary>What setting the bots that may use a computer came to, and the computer as it is now when it was set.</summary>
public sealed record SetConnectorBotsResult(ConnectorSummary? Connector, string? Problem)
{
    public static SetConnectorBotsResult Set(ConnectorSummary connector) => new(connector, null);

    public static SetConnectorBotsResult NotFound() => new(null, null);

    public static SetConnectorBotsResult Refused(string problem) => new(null, problem);
}


/// <summary>
/// The completed result returned by <see cref="ConnectorBroker.RunJob"/>. <see cref="Picture"/> is the PNG a screen
/// job's result carried, handed over in process and never stored; null for every other job.
/// </summary>
public sealed record ConnectorJobOutcome(JsonElement Result, bool IsError, bool Truncated, byte[]? Picture = null);


/// <summary>Outcome of a connector's long-poll claim request.</summary>
public enum ClaimJobOutcome
{
    Assigned,
    Empty,
    Unauthorized,
}


/// <summary>Result of <see cref="ConnectorBroker.Claim"/>.</summary>
public sealed record ClaimJobResult(ClaimJobOutcome Outcome, ConnectorJobAssignment? Job)
{
    public static ClaimJobResult Assigned(ConnectorJobAssignment job) => new(ClaimJobOutcome.Assigned, job);

    public static ClaimJobResult Empty() => new(ClaimJobOutcome.Empty, null);

    public static ClaimJobResult Unauthorized() => new(ClaimJobOutcome.Unauthorized, null);
}


/// <summary>Outcome of a connector's heartbeat request.</summary>
public enum HeartbeatJobOutcome
{
    Renewed,
    Cancel,
    Conflict,
}


/// <summary>Outcome of posting streamed output or a final result for a claimed job.</summary>
public enum JobWriteOutcome
{
    Accepted,
    Invalid,
    TooLarge,
    Conflict,
    Gone,
}


/// <summary>Result of <see cref="ConnectorBroker.SubmitOutput"/> or <see cref="ConnectorBroker.SubmitResult"/>.</summary>
public sealed record JobWriteResult(JobWriteOutcome Outcome, string? Problem = null)
{
    public static JobWriteResult Accepted() => new(JobWriteOutcome.Accepted);

    public static JobWriteResult Invalid(string problem) => new(JobWriteOutcome.Invalid, problem);

    public static JobWriteResult TooLarge(string problem) => new(JobWriteOutcome.TooLarge, problem);

    public static JobWriteResult Conflict() => new(JobWriteOutcome.Conflict);

    public static JobWriteResult Gone() => new(JobWriteOutcome.Gone);
}
