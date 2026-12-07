namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class CardAnswerQuoteTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly Guid person = Guid.Parse("0196f1a0-0000-7000-8000-000000000133");

    #endregion

    #region Public Methods

    [Fact]
    public void An_answer_to_quick_replies_quotes_the_card_title_after_the_card_is_gone()
    {
        var messages = Draw();
        var quote = messages.Single(message => message.Text is "Continue").Quote;

        quote.Should().NotBeNull();
        quote!.Text.Should().Be("Next");
        quote.CardCallId.Should().Be(Guid.Parse("0196f1a0-0000-7000-8000-000000000150"));
        quote.Reachable.Should().BeFalse();
        messages.AllTools().Should().NotContain(tool => tool.Id == quote.CardCallId);
    }

    [Fact]
    public void An_answer_to_a_picker_quotes_the_card_title()
    {
        var quote = Draw().Single(message => message.Text is "Returns").Quote;

        quote.Should().NotBeNull();
        quote!.Text.Should().Be("[Sample report](https://example.test)");
        quote.Reachable.Should().BeTrue();
    }

    [Fact]
    public void An_answer_to_a_form_quotes_the_card_title()
    {
        var quote = Draw().Single(message => message.Text is "Day: 2026-12-12").Quote;

        quote.Should().NotBeNull();
        quote!.Text.Should().Be("Sample form");
        quote.Reachable.Should().BeTrue();
    }

    [Fact]
    public void A_card_with_an_empty_title_is_quoted_by_its_text()
    {
        var stored = ReadMessages();
        var form = stored[1].Parts.Single(part =>
            part.ToolCallId == Guid.Parse("0196f1a0-0000-7000-8000-000000000152"));
        stored[1] = stored[1] with
        {
            Parts =
            [
                .. stored[1].Parts.Select(part => ReferenceEquals(part, form)
                    ? part with
                    {
                        Result = """
                            {"kind":"form","title":"","text":"Choose the meeting time",
                            "fields":[{"name":"day","label":"Day","type":"date","required":true}],
                            "fallback":"Choose the meeting time\nDay"}
                            """,
                    }
                    : part),
            ],
        };

        var quote = Draw(stored).Single(message => message.Text is "Day: 2026-12-12").Quote;

        quote!.Text.Should().Be("Choose the meeting time");
    }

    [Fact]
    public void An_answer_whose_card_cannot_be_read_quotes_the_bots_question()
    {
        var stored = ReadMessages();
        var picker = stored[1].Parts.Single(part =>
            part.ToolCallId == Guid.Parse("0196f1a0-0000-7000-8000-000000000151"));
        stored[1] = stored[1] with
        {
            Parts =
            [
                .. stored[1].Parts.Select(part =>
                    ReferenceEquals(part, picker) ? part with { Result = "{" } : part),
            ],
        };

        var quote = Draw(stored).Single(message => message.Text is "Returns").Quote;

        quote.Should().NotBeNull();
        quote!.Text.Should().BeNull();
        quote.Reachable.Should().BeFalse();
        ChatRows.QuoteName(quote, "Sample bot").Should().Be("Answer to Sample bot's question.");
    }

    [Fact]
    public void The_live_run_and_the_reopened_conversation_show_the_same_quote()
    {
        var events = Read<RunEventResponse[]>("card-answer-quotes.json");
        var run = RunReducer.Apply(RunView.Start(events[0].RunId), events);
        var reader = new CardReader(person, ReadOnly: false, IsShared: false);
        var live = run.Messages.ToChatMessages(
            run.ToolCalls.ToDictionary(call => call.ToolCallId),
            run,
            cardReader: reader);
        var reopened = ReadMessages().Select(MessageView.From).ToChatMessages(cardReader: reader);

        live.Where(message => message.Quote is not null)
            .Select(message => (message.Text, message.Quote))
            .Should().Equal(reopened.Where(message => message.Quote is not null)
                .Select(message => (message.Text, message.Quote)));
    }

    [Fact]
    public void The_quote_is_reachable_only_while_the_card_is_drawn()
    {
        var messages = Draw();

        messages.Single(message => message.Text is "Continue").Quote!.Reachable.Should().BeFalse();
        messages.Single(message => message.Text is "Returns").Quote!.Reachable.Should().BeTrue();
        messages.Single(message => message.Text is "Day: 2026-12-12").Quote!.Reachable.Should().BeTrue();
    }

    [Fact]
    public void A_person_message_without_an_answer_part_has_no_quote()
    {
        var stored = ReadMessages();
        var last = stored[^1];
        stored[^1] = last with { Parts = [last.Parts[0]] };

        Draw(stored).Single(message => message.Text is "Continue").Quote.Should().BeNull();
    }

    #endregion

    #region Private Methods

    private static IReadOnlyList<ChatMessage> Draw() => Draw(ReadMessages());

    private static IReadOnlyList<ChatMessage> Draw(IReadOnlyList<MessageResponse> stored) =>
        stored.Select(MessageView.From).ToChatMessages(cardReader: new(person, false, false));

    private static MessageResponse[] ReadMessages() => Read<MessageResponse[]>("card-answer-quotes.messages.json");

    private static T Read<T>(string fixture) =>
        JsonSerializer.Deserialize<T>(
            File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Fixtures", fixture)),
            json)!;

    #endregion
}
