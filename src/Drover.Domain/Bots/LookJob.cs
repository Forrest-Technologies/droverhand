namespace Drover.Domain.Bots;

/// <summary>
/// The server's work on one bot's animated look, kept so the work goes on when the page that asked for it is closed
/// and can be shown again when it is opened. A bot has at most one. The finished sheet and still picture are stored
/// files that belong to the bot but are not its look until a person accepts them.
/// </summary>
public sealed class LookJob : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid BotId { get; set; }

    /// <summary>The person who asked. The model calls the job makes are recorded as theirs.</summary>
    public Guid StartedByUserId { get; set; }

    public string Status { get; set; } = string.Empty;

    public string Step { get; set; } = string.Empty;

    public string Description { get; set; } = string.Empty;

    /// <summary>The picture the look is made from, or null when the character comes from the description alone.</summary>
    public Guid? SourceFileId { get; set; }

    /// <summary>True when the job stored the source picture itself, so discarding the job removes it.</summary>
    public bool OwnsSource { get; set; }

    public Guid? ModelConnectionId { get; set; }

    public string? Model { get; set; }

    public string? Problem { get; set; }

    public string? Note { get; set; }

    public Guid? SheetFileId { get; set; }

    public Guid? StillFileId { get; set; }

    public SpriteSheet? Sheet { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    /// <summary>When the worker last moved the job on. A working job that stops moving was lost with its server.</summary>
    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
