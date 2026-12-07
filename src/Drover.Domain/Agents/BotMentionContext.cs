namespace Drover.Domain.Agents;

/// <summary>Quoted mention answers and messages deferred because their checked revision is no longer current.</summary>
public sealed record BotMentionContext(
    IReadOnlyDictionary<Guid, IReadOnlyList<MessagePart>> References,
    IReadOnlySet<Guid> DeferredMessages);
