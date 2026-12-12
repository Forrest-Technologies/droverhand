namespace Drover.Agents.Memory;

/// <summary>Keep only immutable text across turns. Each call owns its message and source metadata.</summary>
internal static class RecallMessages
{
    public static AIContext Prepend(AIContext given, string? text, string source)
    {
        if (text is null)
        {
            return given;
        }

        var message = new ChatMessage(ChatRole.User, text)
            .WithAgentRequestMessageSource(AgentRequestMessageSourceType.AIContextProvider, source);
        return new AIContext
        {
            Instructions = given.Instructions,
            Tools = given.Tools,
            Messages = (given.Messages ?? []).Prepend(ModelChatMapping.AsReference(message)),
        };
    }
}
