namespace Drover.Domain.Models;

/// <summary>
/// One model a person starred in a space. The audience is always that one person, never everyone, so the database
/// shows the row only inside a transaction running for them, and a favorite follows the person to every device. The
/// model is named by its id as the connection's catalog lists it. A refresh that removes the model keeps the row: the
/// model is simply not shown while it is not offered.
/// </summary>
public sealed class ModelFavorite : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid SpaceId { get; set; }

    /// <summary>The person who starred the model. Never <see cref="Audience.Everyone"/>.</summary>
    public Guid AudienceUserId { get; set; }

    public Guid ModelConnectionId { get; set; }

    public required string Model { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    #endregion
}
