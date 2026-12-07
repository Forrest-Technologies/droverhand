namespace Drover.Engine.Models;

/// <summary>What starring or unstarring a model came to: whether the connection is in the space, and why not when the model's name is refused.</summary>
public sealed record FavoriteChange(bool ConnectionFound, string? Problem = null);

/// <summary>
/// A person's starred models in a space. The person is always the caller, taken from the tenant, never from a
/// request. Starring is idempotent: starring a starred model, or unstarring one that is not, changes nothing.
/// </summary>
public sealed class ModelFavoriteService(
    ModelFavoriteRepository favorites,
    ModelConnectionRepository connections,
    TenantContext tenant,
    TimeProvider time)
{
    #region Public Methods

    /// <summary>
    /// Stars or unstars the model for the calling person. A favorite whose model a refresh later removed is kept, so
    /// starring does not look the model up in the catalog: the connection must be in the space, and that is all.
    /// </summary>
    public async Task<FavoriteChange> SetFavorite(
        Guid connectionId,
        string? model,
        bool favorite,
        CancellationToken cancellationToken)
    {
        if (await connections.FindConnection(connectionId, cancellationToken) is not { } connection
            || tenant.UserId is not { } userId
            || userId == Audience.Everyone)
        {
            return new FavoriteChange(false);
        }

        var name = model?.Trim();

        if (string.IsNullOrEmpty(name))
        {
            return new FavoriteChange(true, "Name the model.");
        }

        if (name.Length > FieldLimits.ModelName)
        {
            return new FavoriteChange(true, $"A model's name is at most {FieldLimits.ModelName} characters.");
        }

        if (favorite)
        {
            await favorites.AddFavorite(connection.SpaceId, userId, connectionId, name, time.GetUtcNow(), cancellationToken);
        }
        else
        {
            await favorites.RemoveFavorite(userId, connectionId, name, cancellationToken);
        }

        return new FavoriteChange(true);
    }

    #endregion
}
