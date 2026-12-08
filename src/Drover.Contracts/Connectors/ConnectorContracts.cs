namespace Drover.Contracts.Connectors;

/// <summary>One folder a person offered on their paired computer.</summary>
public sealed record ConnectorFolderItem(string Name, string Path);


/// <summary>One paired computer belonging to the signed-in person in a space.</summary>
public sealed record ConnectorSummary(
    Guid Id,
    string Name,
    string Platform,
    string? Version,
    IReadOnlyList<ConnectorFolderItem> Folders,
    IReadOnlyList<string> Agents,
    bool AllowRoutines,
    bool AllowShared,
    bool Connected,
    DateTimeOffset? LastSeenAt,
    DateTimeOffset PairedAt);


/// <summary>
/// A one-time pairing code shown to the person so they can pair a computer. No command is included: the client builds
/// the command from the origin it is signed in to. Prints only the type name so the code never reaches a log.
/// </summary>
public sealed record ConnectorPairingResponse(Guid ConnectorId, string Code, DateTimeOffset ExpiresAt)
{
    public override string ToString() => nameof(ConnectorPairingResponse);
}


/// <summary>
/// Sent by a connector to exchange a one-time pairing code for its bearer credential. Prints only the type name so
/// the code never reaches a log.
/// </summary>
public sealed record PairConnectorRequest(string Code, string Name, string Platform, string? Version = null)
{
    public override string ToString() => nameof(PairConnectorRequest);
}


/// <summary>
/// The state a connector reports for itself: offered folders, installed agents, client version, and the two
/// per-computer switches (<see cref="AllowRoutines"/> and <see cref="AllowShared"/>) that only the connector may set.
/// </summary>
public sealed record ConnectorStateRequest(
    IReadOnlyList<ConnectorFolderItem> Folders,
    IReadOnlyList<string> Agents,
    string? Version,
    bool AllowRoutines,
    bool AllowShared);
