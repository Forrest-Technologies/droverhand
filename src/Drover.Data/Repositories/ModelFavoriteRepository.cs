namespace Drover.Data.Repositories;

/// <summary>
/// The models a person starred, as rows. Row-level security shows a transaction the rows of its own person and
/// nobody else's, and every read and write here also names the person, so a bug in the policy could not mix people
/// up. Runs inside the caller's scope.
/// </summary>
public sealed class ModelFavoriteRepository(DroverDbContext db)
{
    #region Public Methods

    /// <summary>Every model the person starred in the transaction's space, as the connection and the model id.</summary>
    public async Task<HashSet<(Guid ConnectionId, string Model)>> ListFavorites(Guid userId, CancellationToken cancellationToken) =>
        [.. (await db.ModelFavorites.AsNoTracking()
                .Where(favorite => favorite.AudienceUserId == userId)
                .Select(favorite => new { favorite.ModelConnectionId, favorite.Model })
                .ToListAsync(cancellationToken))
            .Select(favorite => (favorite.ModelConnectionId, favorite.Model))];

    /// <summary>
    /// Stars the model for the person, or does nothing when it is starred already. Written as one statement, so two
    /// requests that race leave one row.
    /// </summary>
    public Task AddFavorite(
        Guid spaceId,
        Guid userId,
        Guid connectionId,
        string model,
        DateTimeOffset createdAt,
        CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            INSERT INTO model_favorites (space_id, audience_user_id, model_connection_id, model, created_at)
            VALUES ({spaceId}, {userId}, {connectionId}, {model}, {createdAt})
            ON CONFLICT DO NOTHING
            """,
            cancellationToken);

    /// <summary>Unstars the model for the person, or does nothing when it is not starred.</summary>
    public Task RemoveFavorite(Guid userId, Guid connectionId, string model, CancellationToken cancellationToken) =>
        db.ModelFavorites
            .Where(favorite => favorite.AudienceUserId == userId
                && favorite.ModelConnectionId == connectionId
                && favorite.Model == model)
            .ExecuteDeleteAsync(cancellationToken);

    #endregion
}
