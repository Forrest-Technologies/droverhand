namespace Drover.Adapters.OpenAICompatible;

/// <summary>Applies the editor identity and per-turn headers expected by the Copilot model endpoints.</summary>
internal sealed class CopilotRequestHeaders : PipelinePolicy
{
    #region Private Fields

    private const string EditorVersion = "vscode/1.104.0";

    private const string PluginVersion = "copilot-chat/0.31.0";

    private const string IntegrationId = "vscode-chat";

    #endregion

    #region Properties

    public static CopilotRequestHeaders Instance { get; } = new();

    #endregion

    #region Public Methods

    public static void Apply(HttpRequestMessage request, bool initiatedByAgent = false, bool vision = false)
    {
        request.Headers.UserAgent.Clear();
        request.Headers.UserAgent.ParseAdd(CopilotPlanOptions.UserAgent);
        SetStatic(name => request.Headers.Remove(name), (name, value) => request.Headers.TryAddWithoutValidation(name, value));
        SetDynamic(
            initiatedByAgent,
            vision,
            name => request.Headers.Remove(name),
            (name, value) => request.Headers.TryAddWithoutValidation(name, value));
    }

    public static void Apply(HttpRequestMessage request, string body) =>
        Apply(request, InitiatedByAgent(body), HasVision(body));

    #endregion

    #region Interface Implementations

    public override void Process(PipelineMessage message, IReadOnlyList<PipelinePolicy> pipeline, int currentIndex)
    {
        Apply(message);
        ProcessNext(message, pipeline, currentIndex);
    }

    public override ValueTask ProcessAsync(PipelineMessage message, IReadOnlyList<PipelinePolicy> pipeline, int currentIndex)
    {
        Apply(message);
        return ProcessNextAsync(message, pipeline, currentIndex);
    }

    #endregion

    #region Private Methods

    private static void Apply(PipelineMessage message)
    {
        var body = ReadBody(message);
        SetStatic(_ => { }, message.Request.Headers.Set);
        SetDynamic(InitiatedByAgent(body), HasVision(body), _ => { }, message.Request.Headers.Set);
    }

    private static void SetStatic(Action<string> remove, Action<string, string> set)
    {
        Dictionary<string, string> values = new(StringComparer.Ordinal)
        {
            ["Editor-Version"] = EditorVersion,
            ["Editor-Plugin-Version"] = PluginVersion,
            ["Copilot-Integration-Id"] = IntegrationId,
            ["User-Agent"] = CopilotPlanOptions.UserAgent,
            ["Openai-Intent"] = "conversation-panel",
            ["X-Github-Api-Version"] = "2025-04-01",
        };

        foreach (var (name, value) in values)
        {
            remove(name);
            set(name, value);
        }
    }

    private static void SetDynamic(
        bool initiatedByAgent,
        bool vision,
        Action<string> remove,
        Action<string, string> set)
    {
        remove("X-Initiator");
        set("X-Initiator", initiatedByAgent ? "agent" : "user");
        remove("Copilot-Vision-Request");

        if (vision)
        {
            set("Copilot-Vision-Request", "true");
        }
    }

    private static bool InitiatedByAgent(string body)
    {
        if (body.Length == 0)
        {
            return false;
        }

        using var document = JsonDocument.Parse(body);
        return document.RootElement.EnumerateTree()
            .Any(element => Text(element, "role") is "tool"
                || Text(element, "type") is "tool_result" or "function_call_output");
    }

    private static bool HasVision(string body)
    {
        if (body.Length == 0)
        {
            return false;
        }

        using var document = JsonDocument.Parse(body);
        return document.RootElement.EnumerateTree()
            .Any(element => Text(element, "type") is "image_url" or "input_image"
                || Text(element, "media_type")?.StartsWith("image/", StringComparison.OrdinalIgnoreCase) == true);
    }

    private static string? Text(JsonElement element, string name) =>
        element.ValueKind is JsonValueKind.Object
        && element.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    private static string ReadBody(PipelineMessage message)
    {
        if (message.Request.Content is not { } content)
        {
            return string.Empty;
        }

        using var buffer = new MemoryStream();
        content.WriteTo(buffer, message.CancellationToken);
        message.Request.Content = BinaryContent.Create(BinaryData.FromBytes(buffer.ToArray()));
        return Encoding.UTF8.GetString(buffer.ToArray());
    }

    #endregion
}

internal static class CopilotJsonTraversal
{
    #region Public Methods

    public static IEnumerable<JsonElement> EnumerateTree(this JsonElement element)
    {
        yield return element;

        switch (element.ValueKind)
        {
            case JsonValueKind.Object:
                foreach (var property in element.EnumerateObject())
                {
                    foreach (var child in property.Value.EnumerateTree())
                    {
                        yield return child;
                    }
                }
                break;
            case JsonValueKind.Array:
                foreach (var child in element.EnumerateArray())
                {
                    foreach (var descendant in child.EnumerateTree())
                    {
                        yield return descendant;
                    }
                }
                break;
        }
    }

    #endregion
}
