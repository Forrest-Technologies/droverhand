namespace Drover.Ui.Bots;

/// <summary>A place a bot may go in the tree: beneath <see cref="BotId"/>, or at the top when that is null. <see cref="Current"/> marks where it is now.</summary>
public sealed record ParentChoice(Guid? BotId, string Name, bool Current);
