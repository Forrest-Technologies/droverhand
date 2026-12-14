namespace Drover.ClaudeRunner;

/// <summary>
/// What the server asks of one turn: the model, the bot's instructions, the tools the model may ask for, and the
/// content of the one user message (text and image blocks).
/// </summary>
public sealed partial record TurnRequest(string Model, string? System, JsonArray Tools, JsonArray Content)
{
    #region Public Methods

    /// <summary>The request in <paramref name="body"/>, or null with the reason when it is not one the runner accepts.</summary>
    public static (TurnRequest? Request, string? Problem) Read(JsonNode? body)
    {
        if (body is not JsonObject root)
        {
            return (null, "The body is not a JSON object.");
        }

        var model = Text(root["model"]);
        if (!IsModelName(model))
        {
            return (null, "The model is missing or not a model name.");
        }

        if (root["system"] is { } system && system.GetValueKind() != JsonValueKind.String)
        {
            return (null, "The instructions are not text.");
        }

        if ((root["tools"] ?? new JsonArray()) is not JsonArray tools || !tools.All(IsTool))
        {
            return (null, "A tool is not a name, a description and an input schema.");
        }

        if (root["content"] is not JsonArray { Count: > 0 } content || !content.All(IsBlock))
        {
            return (null, "The message is not a list of text and image blocks.");
        }

        return (new TurnRequest(model, Text(root["system"]), (JsonArray)tools.DeepClone(), (JsonArray)content.DeepClone()), null);
    }

    /// <summary>True for a name the tool could take as a model: an alias, a full name, or either with a suffix such as <c>[1m]</c>.</summary>
    public static bool IsModelName([NotNullWhen(true)] string? model) => model is not null && ModelPattern().IsMatch(model);

    #endregion

    #region Private Methods

    private static string? Text(JsonNode? node) => node?.GetValueKind() == JsonValueKind.String ? node.GetValue<string>() : null;

    private static bool IsTool(JsonNode? node) =>
        node is JsonObject tool
        && Text(tool["name"]) is { } name && ToolPattern().IsMatch(name)
        && (tool["description"] is null || tool["description"]!.GetValueKind() == JsonValueKind.String)
        && tool["inputSchema"] is JsonObject;

    private static bool IsBlock(JsonNode? node) =>
        node is JsonObject block && Text(block["type"]) is "text" or "image";

    [GeneratedRegex(@"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}\z", RegexOptions.CultureInvariant)]
    private static partial Regex ModelPattern();

    [GeneratedRegex(@"^[A-Za-z0-9_-]{1,64}\z", RegexOptions.CultureInvariant)]
    private static partial Regex ToolPattern();

    #endregion
}
