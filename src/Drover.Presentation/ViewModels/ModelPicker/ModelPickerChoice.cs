namespace Drover.Presentation.ViewModels.ModelPicker;

/// <summary>
/// The whole wanted state of a model choice, never a patch: the connection and model, the reasoning effort and the web
/// search, always together. A null model keeps the bot's own. A null effort or web search follows the bot, an empty
/// effort is the model's own default, and every member null goes back to the bot's default.
/// </summary>
public sealed record ModelPickerChoice(Guid? ConnectionId, string? Model, string? ReasoningEffort, string? WebSearch);

/// <summary>One model of one connection, named the way the server names it.</summary>
public sealed record ModelRef(Guid ConnectionId, string Model);

/// <summary>
/// What the picker is given to show. <paramref name="Current"/> is the model that answers now, with the effort and web
/// search as stored: null for either follows the bot. <paramref name="FollowsBot"/> is true when the conversation
/// takes everything from the bot, which is when the "Use the bot's default" row is the current one.
/// </summary>
public sealed record ModelPickerInput(
    IReadOnlyList<ConversationModelOption> Models,
    IReadOnlyList<UnavailableModelConnection> Unavailable,
    ModelPickerChoice Current,
    string? CurrentName = null,
    string? BotReasoningEffort = null,
    string BotWebSearch = "off",
    bool OffersBotDefault = false,
    bool FollowsBot = false,
    bool CanAddConnections = false);
