namespace Drover.Domain.Tests.Bots;

public sealed class CompactionTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions stored = new(JsonSerializerDefaults.Web)
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        Converters = { new JsonStringEnumConverter(JsonNamingPolicy.SnakeCaseLower) },
    };

    #endregion

    #region Strategy words

    [Theory]
    [InlineData("summarization", CompactionStrategy.Summarization)]
    [InlineData("sliding_window", CompactionStrategy.SlidingWindow)]
    [InlineData("truncation", CompactionStrategy.SlidingWindow)]
    [InlineData("none", CompactionStrategy.Summarization)]
    [InlineData("tool_results", CompactionStrategy.Summarization)]
    [InlineData("a_word_nobody_used", CompactionStrategy.Summarization)]
    [InlineData("", CompactionStrategy.Summarization)]
    [InlineData(null, CompactionStrategy.Summarization)]
    public void A_word_of_this_or_an_earlier_release_reads_as_a_strategy_that_exists(string? word, CompactionStrategy expected) =>
        CompactionStrategyJson.Read(word).Should().Be(expected);

    [Theory]
    [InlineData("{\"compaction\":\"none\"}", CompactionStrategy.Summarization)]
    [InlineData("{\"compaction\":\"truncation\"}", CompactionStrategy.SlidingWindow)]
    [InlineData("{\"compaction\":\"tool_results\"}", CompactionStrategy.Summarization)]
    [InlineData("{\"compaction\":7}", CompactionStrategy.Summarization)]
    [InlineData("{\"compaction\":null}", CompactionStrategy.Summarization)]
    [InlineData("{\"compaction\":{\"a\":[1]}}", CompactionStrategy.Summarization)]
    [InlineData("{}", CompactionStrategy.Summarization)]
    public void Stored_settings_always_load_whatever_the_compaction_holds(string json, CompactionStrategy expected) =>
        JsonSerializer.Deserialize<MemorySettings>(json, stored)!.Compaction.Should().Be(expected);

    [Fact]
    public void Settings_are_written_in_the_words_the_api_uses_and_read_back_equal()
    {
        var settings = new MemorySettings { Compaction = CompactionStrategy.SlidingWindow, CompactAtPercent = 75, KeepRecentMessages = 4 };

        var json = JsonSerializer.Serialize(settings, stored);

        json.Should().Contain("\"compaction\":\"sliding_window\"").And.Contain("\"compact_at_percent\":75");
        JsonSerializer.Deserialize<MemorySettings>(json, stored).Should().Be(settings);
    }

    [Fact]
    public void A_bot_that_says_nothing_summarizes()
    {
        new MemorySettings().Compaction.Should().Be(CompactionStrategy.Summarization);
        new BotDefinition { BotId = Guid.Empty, Name = "x", ModelConnectionId = Guid.Empty, Model = "m" }.Compaction.Should().Be(CompactionStrategy.Summarization);
    }

    [Theory]
    [InlineData("summarization", true)]
    [InlineData("sliding_window", true)]
    [InlineData("none", true)]
    [InlineData("truncation", true)]
    [InlineData("tool_results", true)]
    [InlineData("squash", false)]
    [InlineData(null, false)]
    public void A_request_may_still_use_an_earlier_word_but_not_one_nobody_used(string? word, bool known) =>
        CompactionStrategyJson.IsKnown(word).Should().Be(known);

    #endregion

    #region Where shortening starts

    [Fact]
    public void Half_of_what_the_model_can_read_after_the_room_for_its_answer_is_the_default()
    {
        CompactionThreshold.Tokens(null, null, 128_000, 8_000).Should().Be(60_000);
        CompactionThreshold.Tokens(null, null, 128_000, null).Should().Be((128_000 - CompactionThreshold.DefaultReserveTokens) / 2);
    }

    [Fact]
    public void The_default_share_stops_at_the_ceiling_but_a_chosen_share_or_count_does_not()
    {
        CompactionThreshold.Tokens(null, null, 1_000_000, 8_000).Should().Be(CompactionThreshold.DefaultCeilingTokens);
        CompactionThreshold.Tokens(null, 50, 1_000_000, 8_000).Should().Be(496_000);
        CompactionThreshold.Tokens(200_000, null, 1_000_000, 8_000).Should().Be(200_000);
    }

    [Theory]
    [InlineData(25, 30_000)]
    [InlineData(50, 60_000)]
    [InlineData(75, 90_000)]
    [InlineData(100, 120_000)]
    [InlineData(0, 60_000)]
    [InlineData(101, 60_000)]
    public void A_share_is_taken_of_the_usable_input_and_a_share_out_of_range_means_the_default(int percent, int expected) =>
        CompactionThreshold.Tokens(null, percent, 128_000, 8_000).Should().Be(expected);

    [Fact]
    public void A_token_count_a_person_gave_wins_over_any_share_and_needs_no_model()
    {
        CompactionThreshold.Tokens(12_345, 90, 128_000, 8_000).Should().Be(12_345);
        CompactionThreshold.Tokens(12_345, null, null, null).Should().Be(12_345);
    }

    [Theory]
    [InlineData(null)]
    [InlineData(0)]
    [InlineData(-5)]
    public void Without_a_token_count_or_a_known_context_nothing_is_guessed(int? context) =>
        CompactionThreshold.Tokens(null, 50, context, 1_000).Should().BeNull();

    [Fact]
    public void A_context_no_larger_than_the_room_for_the_answer_gives_no_start_instead_of_one_that_shortens_everything()
    {
        CompactionThreshold.Tokens(null, 50, 1_000, 8_000).Should().BeNull();
        CompactionThreshold.Tokens(null, 50, 4_096, null).Should().BeNull();
        CompactionThreshold.Tokens(null, 100, int.MaxValue, null).Should().BeGreaterThan(0);
        CompactionThreshold.Tokens(500, 50, 1_000, 8_000).Should().Be(500, "a count a person gave is still theirs");
    }

    #endregion

}
