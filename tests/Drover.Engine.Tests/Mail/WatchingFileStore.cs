namespace Drover.Engine.Tests.Mail;

/// <summary>
/// A file store that records, at each save, whether a tenant transaction was open on this flow. An upload that holds a
/// transaction while bytes are written is what the rule forbids, so the store answers it directly.
/// </summary>
public sealed class WatchingFileStore(IFileStore inner) : IFileStore
{
    #region Properties

    public List<bool> TenantOpenDuringSave { get; } = [];

    #endregion

    #region Public Methods

    public Task Save(Guid spaceId, string storageKey, Stream content, CancellationToken cancellationToken)
    {
        TenantOpenDuringSave.Add(TenantScope.IsOpenInCurrentFlow);
        return inner.Save(spaceId, storageKey, content, cancellationToken);
    }

    public Task<Stream?> Open(Guid spaceId, string storageKey, CancellationToken cancellationToken) =>
        inner.Open(spaceId, storageKey, cancellationToken);

    public Task Delete(Guid spaceId, string storageKey, CancellationToken cancellationToken) =>
        inner.Delete(spaceId, storageKey, cancellationToken);

    #endregion
}
