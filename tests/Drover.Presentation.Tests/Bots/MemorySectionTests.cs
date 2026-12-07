namespace Drover.Presentation.Tests.Bots;

public sealed class MemorySectionTests
{
    #region Choices

    [Fact]
    public void A_conversation_is_summarized_or_its_oldest_messages_are_dropped_and_nothing_else_is_offered()
    {
        MemorySectionFields.Strategies.Select(choice => choice.Value).Should().Equal("summarization", "sliding_window");
        MemorySectionFields.Strategies.Select(choice => choice.Label).Should().Equal("Summarizes older messages", "Drops the oldest messages");
        new BotDraft().Compaction.Should().Be("summarization");
    }

    [Fact]
    public void The_start_is_a_share_of_the_models_context_with_half_as_the_default_or_a_number_of_tokens()
    {
        var draft = new BotDraft();

        MemorySectionFields.StartChoices(draft).Select(choice => choice.Value).Should().Equal("25", "50", "75", "90", "tokens");
        MemorySectionFields.StartChoices(draft).Select(choice => choice.Label).Should().Equal(
            "25% of the model's context",
            "50% of the model's context",
            "75% of the model's context",
            "90% of the model's context",
            "A number of tokens");
        MemorySectionFields.StartChoice(draft).Should().Be("50");
    }

    [Fact]
    public void A_share_set_through_the_api_is_listed_among_the_choices_and_never_lost()
    {
        var draft = DraftOf(new MemorySettingsBody(true, "summarization", null, null, CompactAtPercent: 60));

        MemorySectionFields.StartChoices(draft).Select(choice => choice.Value).Should().Equal("25", "50", "60", "75", "90", "tokens");
        MemorySectionFields.StartChoice(draft).Should().Be("60");
        draft.ToRequest().MemorySettings!.CompactAtPercent.Should().Be(60);
    }

    [Fact]
    public void Choosing_a_share_or_tokens_changes_what_the_draft_saves_and_never_both()
    {
        var draft = new BotDraft();

        MemorySectionFields.ChooseStart(draft, "75");
        draft.ToRequest().MemorySettings.Should().BeEquivalentTo(new MemorySettingsBody(false, "summarization", null, null, null, null, 75));

        MemorySectionFields.ChooseStart(draft, MemorySectionFields.TokensChoice);
        draft.CompactAtTokens = "32000";
        draft.ToRequest().MemorySettings.Should().BeEquivalentTo(new MemorySettingsBody(false, "summarization", 32_000, null, null, null, null));

        MemorySectionFields.ChooseStart(draft, "25");
        draft.ToRequest().MemorySettings.Should().BeEquivalentTo(new MemorySettingsBody(false, "summarization", null, null, null, null, 25));
    }

    [Fact]
    public void A_bot_with_a_token_count_opens_on_tokens_and_a_bot_with_none_set_saves_back_none()
    {
        var counted = DraftOf(new MemorySettingsBody(true, "sliding_window", 9_000, 2));
        var plain = DraftOf(new MemorySettingsBody(true, "summarization", null, null));

        MemorySectionFields.StartChoice(counted).Should().Be("tokens");
        counted.ToRequest().MemorySettings.Should().BeEquivalentTo(new MemorySettingsBody(true, "sliding_window", 9_000, 2));
        plain.ToRequest().MemorySettings.Should().BeEquivalentTo(new MemorySettingsBody(true, "summarization", null, null), "opening and saving must not pin the default");
    }

    [Theory]
    [InlineData("none", "summarization")]
    [InlineData("tool_results", "summarization")]
    [InlineData("truncation", "sliding_window")]
    [InlineData("sliding_window", "sliding_window")]
    [InlineData("summarization", "summarization")]
    public void A_word_an_older_server_still_sends_opens_on_a_choice_that_exists(string sent, string shown) =>
        DraftOf(new MemorySettingsBody(true, sent, null, null)).Compaction.Should().Be(shown);

    [Fact]
    public void A_number_that_is_not_whole_is_refused_in_words_only_for_the_start_that_is_in_use()
    {
        var draft = new BotDraft { CompactAtPercent = "abc", CompactAtTokens = "12.5" };

        draft.FindProblem().Should().Contain("share of the model's context").And.Contain("whole number");

        draft.CompactByTokens = true;
        draft.FindProblem().Should().Contain("size at which a conversation is shortened").And.Contain("whole number");
    }

    #endregion

    #region Words under the choices

    [Fact]
    public void The_resolved_size_is_said_once_the_model_is_known_and_never_guessed_before()
    {
        var draft = new BotDraft();

        MemorySectionFields.StartHint(draft, null).Should().BeEmpty();
        MemorySectionFields.StartHint(draft, Model(null, null)).Should().BeEmpty();
        MemorySectionFields.StartHint(draft, Model(128_000, 8_000)).Should().Be("About 60,000 tokens on this model.");

        MemorySectionFields.ChooseStart(draft, "90");
        MemorySectionFields.StartHint(draft, Model(128_000, 8_000)).Should().Be("About 108,000 tokens on this model.");

        draft.MaxOutputTokens = "28000";
        MemorySectionFields.StartHint(draft, Model(128_000, 8_000)).Should().Be("About 90,000 tokens on this model.", "the bot's own answer length sets the room kept for it");
    }

    [Fact]
    public void A_token_count_is_said_as_a_share_and_a_count_past_the_model_is_said_plainly()
    {
        var draft = new BotDraft { CompactByTokens = true, CompactAtTokens = "30000" };

        MemorySectionFields.StartHint(draft, Model(128_000, 8_000)).Should().Be("About 25% of what this model can read.");
        draft.CompactAtTokens = "500000";
        MemorySectionFields.StartHint(draft, Model(128_000, 8_000)).Should().Contain("More than this model can read");
        MemorySectionFields.StartHint(draft, null).Should().BeEmpty();
    }

    [Fact]
    public void The_token_field_suggests_the_default_and_the_keep_count_says_what_it_does_for_the_strategy()
    {
        new BotDraft().DefaultCompactionTokens(Model(128_000, 8_000)).Should().Be(60_000);
        new BotDraft().DefaultCompactionTokens(null).Should().BeNull();
        MemorySectionFields.KeepRecentPlaceholder.Should().Be("6");
        MemorySectionFields.KeepRecentHint(new BotDraft()).Should().Contain("summarized");
        MemorySectionFields.KeepRecentHint(new BotDraft { Compaction = "sliding_window" }).Should().Contain("dropped");
    }

    #endregion

    #region Private Methods

    private static ModelCapabilitiesResponse Model(int? context, int? output) =>
        new(context, output, ToolCalling: true, Streaming: true, Vision: false, Reasoning: false, [], StructuredOutput: false, WebSearch: false);

    private static BotDraft DraftOf(MemorySettingsBody memory) =>
        BotDraft.From(new BotDetail(
            Guid.CreateVersion7(), "Marshal", "marshal", new BotAvatarBody(null, null), "Sample purpose", "Sample instructions",
            Guid.CreateVersion7(), "sample", new ModelSettingsBody(null, null, null, "off", false),
            memory, "none", new SandboxSettingsBody("off", [], null), [],
            "active", null, 0, new BuildLimitsBody(null, null), new RunLimitsBody(null, null, null), null, null));

    #endregion
}
