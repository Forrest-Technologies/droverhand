namespace Drover.Domain.Bots;

/// <summary>
/// How a bot is pictured: a still picture, an animated sheet, or neither. With neither field set the interface
/// shows initials and the bot's own hue. A sheet is one image beside the still picture, with the frames and timing
/// of each state in its description.
/// </summary>
public sealed record BotAvatar
{
    #region Properties

    public string? Emoji { get; init; }

    public Guid? FileId { get; init; }

    public Guid? SheetFileId { get; init; }

    public SpriteSheet? Sheet { get; init; }

    public Guid? SimliFaceId { get; init; }

    public string? TalkingAvatarId { get; init; }

    #endregion
}
