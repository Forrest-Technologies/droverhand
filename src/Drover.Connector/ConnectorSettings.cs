namespace Drover.Connector;

/// <summary>
/// What a connector offers and allows on this computer. The two switches are the person's, set where the connector
/// runs, and are checked on every job whatever the server says. The agents are the programs the person named here;
/// the connector reports their names only.
/// </summary>
public sealed record ConnectorSettings(
    IReadOnlyList<ConnectorFolderItem> Folders,
    IReadOnlyList<AgentCommand> Agents,
    string? Version,
    bool AllowRoutines = false,
    bool AllowShared = false);
