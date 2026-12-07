namespace Drover.Contracts.Models;

/// <summary>
/// Every chat model the caller may use in the space, on every connection, and the connections they cannot use yet.
/// There is no cost filter: this is the list the bot editor chooses from.
/// </summary>
public sealed record ModelChoices(
    IReadOnlyList<ConversationModelOption> Models,
    IReadOnlyList<UnavailableModelConnection> Unavailable);

/// <summary>Stars or unstars a model for the caller in this space. The caller is never named: it is always the signed-in person.</summary>
public sealed record SetModelFavoriteRequest(Guid ConnectionId, string Model, bool Favorite);
