namespace Drover.Contracts.Threads;

/// <summary>
/// How one reaction key stands on a message: how many people reacted with it, and whether the reader is one of them.
/// Summaries come in reaction key order and only for keys the message has.
/// </summary>
public sealed record ReactionSummary(string Key, int Count, bool Mine);
