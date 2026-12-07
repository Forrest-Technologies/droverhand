namespace Drover.Contracts.Bots;

/// <summary>
/// Where a bot goes in the space's tree: beneath <see cref="ParentBotId"/>, a bot of the same space, or at the top
/// when that is null. Everything beneath the bot goes with it.
/// </summary>
public sealed record MoveBotRequest(Guid? ParentBotId);
