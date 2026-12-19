namespace Drover.Adapters.OpenAICompatible;

internal enum CopilotProtocolKind
{
    ChatCompletions,
    Responses,
    AnthropicMessages,
}

internal static class CopilotProtocol
{
    #region Public Methods

    public static CopilotProtocolKind Select(string modelId)
    {
        var id = modelId.ToLowerInvariant();

        if (id.Contains("claude", StringComparison.Ordinal))
        {
            return CopilotProtocolKind.AnthropicMessages;
        }

        return id.StartsWith("gpt-5", StringComparison.Ordinal)
            || id.StartsWith("o1", StringComparison.Ordinal)
            || id.StartsWith("o3", StringComparison.Ordinal)
            || id.StartsWith("o4", StringComparison.Ordinal)
            || id.Contains("codex", StringComparison.Ordinal)
                ? CopilotProtocolKind.Responses
                : CopilotProtocolKind.ChatCompletions;
    }

    public static string Trait(string modelId) => $"copilot-protocol:{Select(modelId).ToString().ToLowerInvariant()}";

    public static ModelCapabilities AnthropicCapabilities() => new()
    {
        ContextTokens = 200_000,
        MaxOutputTokens = 64_000,
        ToolCalling = true,
        Streaming = true,
        Vision = true,
        Reasoning = true,
        StructuredOutput = true,
        PdfInput = true,
        PdfMaxPages = 100,
        PdfMaxBytes = 32 * 1024 * 1024,
    };

    #endregion
}
