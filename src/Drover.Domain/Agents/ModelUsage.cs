namespace Drover.Domain.Agents;

public sealed record ModelUsage(long InputTokens, long OutputTokens)
{
    public long CachedInputTokens { get; init; }

    public long ReasoningTokens { get; init; }
}
