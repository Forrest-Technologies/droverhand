namespace Drover.Client;

/// <summary>
/// A person's own paired computers in a space: listing them, issuing a one-time pairing code, choosing which bots may
/// use one, and removing one. The pairing response holds no command; the client builds it from <see cref="Origin"/>.
/// </summary>
public sealed partial class DroverApi
{
    #region Connectors

    public async Task<byte[]> GetScreenPreview(Guid spaceId, Guid callId, CancellationToken cancellationToken)
    {
        using var response = await Send(HttpMethod.Get, $"{Space(spaceId)}/connectors/screens/{callId}", null, cancellationToken);
        if (!response.IsSuccessStatusCode)
        {
            throw await DroverApiException.From(response, cancellationToken);
        }

        return await response.Content.ReadAsByteArrayAsync(cancellationToken);
    }

    public Task<List<ConnectorSummary>> ListConnectors(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<List<ConnectorSummary>>($"{Space(spaceId)}/connectors", cancellationToken);

    public Task<ConnectorPairingResponse> CreateConnectorPairing(Guid spaceId, CancellationToken cancellationToken = default) =>
        Post<ConnectorPairingResponse>($"{Space(spaceId)}/connectors/pairing", null, cancellationToken);

    public Task<ConnectorSummary> SetConnectorBots(
        Guid spaceId,
        Guid connectorId,
        ConnectorBotsRequest request,
        CancellationToken cancellationToken = default) =>
        Send<ConnectorSummary>(HttpMethod.Put, $"{Space(spaceId)}/connectors/{connectorId}/bots", request, cancellationToken);

    public Task RemoveConnector(Guid spaceId, Guid connectorId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/connectors/{connectorId}", cancellationToken);

    #endregion
}
