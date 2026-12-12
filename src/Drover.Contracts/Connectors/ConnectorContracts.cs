namespace Drover.Contracts.Connectors;

/// <summary>One folder a person offered on their paired computer.</summary>
public sealed record ConnectorFolderItem(string Name, string Path);


/// <summary>
/// One paired computer belonging to the signed-in person in a space. <see cref="Screen"/> is the screen it offers to
/// bots now, or null when it offers none. <see cref="OnlyChosenBots"/> says whether only <see cref="ChosenBots"/> may
/// use it; when it is false every bot may, as its grants allow.
/// </summary>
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
    DateTimeOffset PairedAt,
    ConnectorScreenItem? Screen = null,
    bool OnlyChosenBots = false,
    IReadOnlyList<ConnectorBotItem>? ChosenBots = null);


/// <summary>A bot its person chose to use one of their computers.</summary>
public sealed record ConnectorBotItem(Guid Id, string Name);


/// <summary>
/// Which bots may use one of the person's computers. <see cref="OnlyChosenBots"/> false lets every bot, and the list is
/// kept for when it is turned on again; true lets only <see cref="BotIds"/>, so none when it is empty.
/// </summary>
public sealed record ConnectorBotsRequest(bool OnlyChosenBots, IReadOnlyList<Guid> BotIds);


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
/// The screen a connector offers: the primary display in pixels and the system it runs (<c>windows</c>,
/// <c>macos</c> or <c>linux</c>).
/// </summary>
public sealed record ConnectorScreenItem(int Width, int Height, string Platform);


/// <summary>
/// The state a connector reports for itself: offered folders, installed agents, client version, the two
/// per-computer switches (<see cref="AllowRoutines"/> and <see cref="AllowShared"/>) that only the connector may set,
/// and the screen it offers. A null <see cref="Screen"/> means it offers none and clears the one stored.
/// </summary>
public sealed record ConnectorStateRequest(
    IReadOnlyList<ConnectorFolderItem> Folders,
    IReadOnlyList<string> Agents,
    string? Version,
    bool AllowRoutines,
    bool AllowShared,
    ConnectorScreenItem? Screen = null,
    bool BrowserEnabled = false);


/// <summary>One job handed to a connector by <c>POST /api/connector/jobs/claim</c>.</summary>
public sealed record ConnectorJobAssignment(
    Guid Id,
    Guid ClaimId,
    string Kind,
    JsonElement Request,
    bool Unattended,
    bool Shared,
    DateTimeOffset LeaseExpiresAt);


/// <summary>Sent by a connector to renew a claimed job's lease and check whether to cancel it.</summary>
public sealed record ConnectorJobHeartbeatRequest(Guid ClaimId);


/// <summary>Returned by <c>POST /api/connector/jobs/{id}/heartbeat</c>.</summary>
public sealed record ConnectorJobHeartbeatResponse(bool Cancel);


/// <summary>One chunk of streamed output posted by a connector while a job runs.</summary>
public sealed record ConnectorJobOutputRequest(Guid ClaimId, string Stream, string Text);


/// <summary>
/// The final result of a claimed job posted to <c>POST /api/connector/jobs/{id}/result</c>. A screen job sends its
/// PNG in <see cref="Picture"/> (base64 on the wire) and only its <c>width</c>, <c>height</c> and text in
/// <see cref="Result"/>: the server hands the picture to the waiting call and never stores it.
/// </summary>
public sealed record ConnectorJobResultRequest(
    Guid ClaimId,
    JsonElement Result,
    bool IsError = false,
    byte[]? Picture = null);
