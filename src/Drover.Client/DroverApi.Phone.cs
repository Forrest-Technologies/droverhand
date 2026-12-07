namespace Drover.Client;

/// <summary>
/// The space's phone connections, unique per provider kind. A key is sent when connecting or replacing one and never
/// comes back. The server allows reading to any member and every change to owners and admins.
/// </summary>
public sealed partial class DroverApi
{
    #region Phone Connections

    public Task<PhoneConnectionViewResponse> GetPhoneConnections(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<PhoneConnectionViewResponse>($"{Space(spaceId)}/phone-connections", cancellationToken);

    public Task<PhoneConnectionResponse> ConnectPhoneConnection(Guid spaceId, SetPhoneConnectionRequest request, CancellationToken cancellationToken = default) =>
        Post<PhoneConnectionResponse>($"{Space(spaceId)}/phone-connections", request, cancellationToken);

    public Task<PhoneConnectionResponse> ReplacePhoneConnectionKey(Guid spaceId, string kind, ReplacePhoneKeyRequest request, CancellationToken cancellationToken = default) =>
        Post<PhoneConnectionResponse>($"{Space(spaceId)}/phone-connections/{Uri.EscapeDataString(kind)}/key", request, cancellationToken);

    public Task<PhoneConnectionTestResponse> TestPhoneConnection(Guid spaceId, string kind, CancellationToken cancellationToken = default) =>
        Post<PhoneConnectionTestResponse>($"{Space(spaceId)}/phone-connections/{Uri.EscapeDataString(kind)}/test", null, cancellationToken);

    public Task DisconnectPhoneConnection(Guid spaceId, string kind, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/phone-connections/{Uri.EscapeDataString(kind)}", cancellationToken);

    #endregion
}
