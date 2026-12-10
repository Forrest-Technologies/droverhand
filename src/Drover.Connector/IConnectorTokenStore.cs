namespace Drover.Connector;

/// <summary>
/// What the connector keeps between starts: the server, its refresh token and the names it was paired under.
/// The host supplies where it lives: a file only the person can read for the command line program, the platform's
/// secure storage for the desktop app.
/// </summary>
public sealed record ConnectorCredential(
    Uri Origin,
    string RefreshToken,
    Guid ConnectorId,
    string ConnectorName,
    string AccountName,
    string SpaceName)
{
    public override string ToString() => $"{nameof(ConnectorCredential)} {{ {ConnectorName} }}";
}

/// <summary>Where a connector keeps its <see cref="ConnectorCredential"/>.</summary>
public interface IConnectorTokenStore
{
    Task<ConnectorCredential?> Load(CancellationToken cancellationToken);

    Task Save(ConnectorCredential credential, CancellationToken cancellationToken);

    Task Delete(CancellationToken cancellationToken);
}
