namespace Drover.Engine.Runs;

/// <summary>Short-lived, private previews. No pixels enter the tool event or conversation history.</summary>
public sealed class ScreenPreviews(TimeProvider time) : IDisposable
{
    #region Private Fields

    private readonly MemoryCache pictures = new(new MemoryCacheOptions { SizeLimit = 64 * 1024 * 1024 });

    #endregion

    #region Public Methods

    internal bool Keep(RunTenant tenant, Guid callId, byte[] png)
    {
        if (png.Length is 0 or > ConnectorLimits.MaxPictureBytes)
        {
            return false;
        }

        var key = (tenant.SpaceId, tenant.UserId, callId);
        var lifetime = TimeSpan.FromMinutes(10);
        var entry = new Picture(png, time.GetUtcNow() + lifetime);
        pictures.Set(key, entry, new MemoryCacheEntryOptions { Size = png.Length, AbsoluteExpirationRelativeToNow = lifetime });
        return pictures.TryGetValue(key, out _);
    }

    public byte[]? Read(Guid spaceId, Guid userId, Guid callId) =>
        pictures.TryGetValue<Picture>((spaceId, userId, callId), out var picture)
            && picture is not null && picture.Expires > time.GetUtcNow() ? picture.Bytes : null;

    public void Dispose() => pictures.Dispose();

    #endregion

    #region Nested Types

    private sealed record Picture(byte[] Bytes, DateTimeOffset Expires);

    #endregion
}
