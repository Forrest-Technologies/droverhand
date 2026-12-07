namespace Drover.Domain.Threads;

/// <summary>
/// One reaction on one message, by one person or one bot. The audience is inherited from the message, so a reaction
/// never reaches more people than the message does. <see cref="Reason"/> and <see cref="Note"/> are kept for what the
/// reaction meant and what was wrong; nothing writes them yet.
/// </summary>
public sealed class MessageReaction : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    /// <summary>The thread of the message, set by the server. It is a plain column: the message key already cascades.</summary>
    public Guid ThreadId { get; set; }

    public Guid MessageId { get; set; }

    public Guid? ReactorUserId { get; set; }

    public Guid? ReactorBotId { get; set; }

    public string Key { get; set; } = string.Empty;

    /// <summary>What was wrong, on a bad reaction. Null in this issue.</summary>
    public string? Note { get; set; }

    /// <summary>Why a reaction was taken, where a later issue records it. Null in this issue.</summary>
    public string? Reason { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    #endregion
}
