namespace Drover.Domain.Projects;

/// <summary>
/// A work area inside one space that groups conversations and holds shared instructions. The bot selection applies
/// to incoming conversations. The folder has no audience of its own. Every member of the space reads it, and owners and admins change it.
/// </summary>
public sealed class Project : ISpaceOwned
{
    #region Private Fields

    public const int MaxNameLength = FieldLimits.ProjectName;

    public const int MaxDescriptionLength = FieldLimits.ProjectDescription;

    public const int MaxInstructionsLength = FieldLimits.ProjectInstructions;

    #endregion

    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public required string Name { get; set; }

    public string Description { get; set; } = string.Empty;

    /// <summary>Empty allows any bot. Changing this list leaves existing conversations intact.</summary>
    public List<Guid> BotIds { get; set; } = [];

    public string Instructions { get; set; } = string.Empty;

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
