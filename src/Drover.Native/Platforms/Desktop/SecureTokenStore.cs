namespace Drover.Native.Platform;

/// <summary>The connector's token kept in the app's secure storage under one key, never in a file.</summary>
internal sealed class SecureTokenStore(ISecureStorage storage, string key) : IConnectorTokenStore
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = JsonSerializerOptions.Web;

    #endregion

    #region Interface Implementations

    public async Task<ConnectorCredential?> Load(CancellationToken cancellationToken) =>
        await storage.GetAsync(key) is { Length: > 0 } text ? JsonSerializer.Deserialize<ConnectorCredential>(text, json) : null;

    public Task Save(ConnectorCredential credential, CancellationToken cancellationToken) =>
        storage.SetAsync(key, JsonSerializer.Serialize(credential, json));

    public Task Delete(CancellationToken cancellationToken)
    {
        storage.Remove(key);
        return Task.CompletedTask;
    }

    #endregion
}
