namespace Drover.Domain.Bots;

/// <summary>
/// Reads a compaction strategy leniently and writes it as the API spells it. Earlier releases also stored
/// <c>none</c>, <c>truncation</c> and <c>tool_results</c>; a bot holding one must still load, so each reads as the
/// nearest strategy left, and so does a word nobody knows. A stored value never makes a bot unreadable.
/// </summary>
public sealed class CompactionStrategyJson : JsonConverter<CompactionStrategy>
{
    #region Public Methods

    public static CompactionStrategy Read(string? word) =>
        word switch
        {
            "sliding_window" or "truncation" => CompactionStrategy.SlidingWindow,
            _ => CompactionStrategy.Summarization,
        };

    /// <summary>
    /// True for a word this release writes or an earlier one did, so a request that still uses an old word is read
    /// instead of refused, while a word nobody ever used is still told so.
    /// </summary>
    public static bool IsKnown(string? word) => word is "summarization" or "sliding_window" or "none" or "truncation" or "tool_results";

    public override CompactionStrategy Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType is not JsonTokenType.String)
        {
            reader.Skip();
            return CompactionStrategy.Summarization;
        }

        return Read(reader.GetString());
    }

    public override void Write(Utf8JsonWriter writer, CompactionStrategy value, JsonSerializerOptions options) =>
        writer.WriteStringValue(value is CompactionStrategy.SlidingWindow ? "sliding_window" : "summarization");

    #endregion
}
