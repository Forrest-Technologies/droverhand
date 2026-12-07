namespace Drover.Contracts.Threads;

/// <summary>
/// The models a conversation may answer with. <see cref="BotModel"/> is the bot's own model, named
/// <see cref="BotModelName"/>; it answers while <see cref="Chosen"/> is null. <see cref="Chosen"/> is the model the
/// conversation answers with in its place. <see cref="Models"/> are the models it may choose. Newer clients ask for
/// all connections; older clients receive the bot connection they have always received.
/// <see cref="ReasoningEffort"/> and <see cref="WebSearch"/> are the conversation's own values: null follows the bot's
/// setting, an empty effort is the model's default (no effort is sent), and any other effort is one level; web search is
/// <c>off</c>, <c>automatic</c> or <c>on</c>. <see cref="BotReasoningEffort"/> and <see cref="BotWebSearch"/> are the
/// bot's own, so a client can show what "follows the bot" means. These four are filled only for a client that asked
/// for all connections.
/// </summary>
public sealed record ConversationModelChoice(
    string BotModel,
    string BotModelName,
    string? Chosen,
    IReadOnlyList<ConversationModelOption> Models,
    Guid? BotModelConnectionId = null,
    Guid? ChosenConnectionId = null,
    string? ReasoningEffort = null,
    string? WebSearch = null,
    string? BotReasoningEffort = null,
    string BotWebSearch = "off")
{
    #region Properties

    /// <summary>
    /// Every connection of the space the person cannot use yet, none hidden. Their models are not in
    /// <see cref="Models"/>. Empty for a client that did not ask for all connections.
    /// </summary>
    public IReadOnlyList<UnavailableModelConnection> Unavailable { get; init; } = [];

    #endregion
}

/// <summary>
/// One model a conversation may choose: its id, the name people read, and its connection when supplied. The members
/// after <see cref="Provider"/> are filled only for a client that asked for all connections, and by the space's model
/// list. <see cref="ReasoningEfforts"/> are the levels the model takes, in the order of the shared level list, and null
/// reads as none. <see cref="WebSearch"/> says whether the model has built-in web search. <see cref="KindName"/> is what
/// a person calls the connection's kind of provider, for searching by it. <see cref="Favorite"/> says whether the
/// caller starred the model in this space.
/// </summary>
public sealed record ConversationModelOption(
    string Model,
    string Name,
    Guid? ConnectionId = null,
    string? Provider = null,
    IReadOnlyList<string>? ReasoningEfforts = null,
    bool WebSearch = false,
    string? KindName = null,
    bool Favorite = false);

/// <summary>
/// A model connection the person cannot use yet. <see cref="Problem"/> is one sentence saying why. <see cref="Action"/>
/// is <c>sign-in</c> when the person needs to sign in to it, otherwise <c>manage</c>.
/// </summary>
public sealed record UnavailableModelConnection(
    Guid ConnectionId,
    string Name,
    string KindName,
    string Problem,
    string Action);

/// <summary>
/// The whole wanted state of a conversation's model, never a patch: a client sends the model, its connection, the
/// reasoning effort and the web search together. A null <see cref="Model"/>, or the bot's own model, keeps the bot's
/// model, and an effort or web search sent with it is still stored for this conversation. Everything null goes back
/// to the bot's own settings. <see cref="ReasoningEffort"/>: null follows the bot, an empty string is the model's own
/// default, anything else is one level. <see cref="WebSearch"/>: null follows the bot, otherwise <c>off</c>,
/// <c>automatic</c> or <c>on</c>.
/// </summary>
public sealed record ChooseModelRequest(
    string? Model,
    Guid? ConnectionId = null,
    string? ReasoningEffort = null,
    string? WebSearch = null);
