namespace Drover.Domain.Bots;

/// <summary>
/// What a bot remembers and how it keeps long threads usable. Stored as JSON on the bot.
/// </summary>
public sealed record MemorySettings
{
    #region Properties

    /// <summary>
    /// Whether the bot keeps notes about the person it works for. Off, its memory tools are not offered to the model
    /// and no note is read into a run, whatever the grants say.
    /// </summary>
    public bool Enabled { get; init; }

    /// <summary>How a long thread is kept inside the model's context. A stored legacy value reads as the nearest one left.</summary>
    [JsonConverter(typeof(CompactionStrategyJson))]
    public CompactionStrategy Compaction { get; init; } = CompactionStrategy.Summarization;

    /// <summary>
    /// The context size, in tokens, at which compaction starts. When set it wins over <see cref="CompactAtPercent"/>.
    /// Null leaves it to the percent.
    /// </summary>
    public int? CompactAtTokens { get; init; }

    /// <summary>
    /// The share of the model's usable input, 1 to 100, at which compaction starts. Null means
    /// <see cref="CompactionThreshold.DefaultPercent"/>. Unused while <see cref="CompactAtTokens"/> is set.
    /// </summary>
    public int? CompactAtPercent { get; init; }

    /// <summary>
    /// How many of the newest messages compaction always leaves untouched. Null means
    /// <see cref="CompactionThreshold.DefaultKeepRecentMessages"/>.
    /// </summary>
    public int? KeepRecentMessages { get; init; }

    /// <summary>The most characters one note may hold. Null leaves the server's limit, MaxMemoryNoteCharacters.</summary>
    public int? MaxNoteCharacters { get; init; }

    /// <summary>
    /// The most characters the bot's notes about one person may hold together. Null leaves the server's limit,
    /// MaxMemoryCharactersPerPerson.
    /// </summary>
    public int? MaxNotesCharacters { get; init; }

    #endregion
}
