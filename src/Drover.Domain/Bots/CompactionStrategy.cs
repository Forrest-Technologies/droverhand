namespace Drover.Domain.Bots;

/// <summary>
/// How a bot keeps a long thread inside its model's context. The names are Drover's, not a framework's. Stored and
/// posted values from earlier releases are read as the nearest of these by <see cref="CompactionStrategyJson"/>.
/// </summary>
public enum CompactionStrategy
{
    /// <summary>Older messages are replaced by a summary the model writes. The default.</summary>
    Summarization,

    /// <summary>The oldest messages are dropped from what the model is sent; the transcript keeps them all.</summary>
    SlidingWindow,
}
