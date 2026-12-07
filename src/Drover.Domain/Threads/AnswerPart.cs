namespace Drover.Domain.Threads;

/// <summary>An answer to a stored card. The same message holds the server-written words in its text part.</summary>
public sealed record AnswerPart(
    Guid ToolCallId,
    IReadOnlyList<int>? Choices,
    string? Text,
    IReadOnlyDictionary<string, string>? Values,
    IReadOnlyList<string>? OtherFields) : MessagePart;
