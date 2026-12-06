namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class AgentCardTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly Guid person = CardFixtures.Person;

    #endregion

    #region Public Methods

    [Fact]
    public void A_reopened_conversation_draws_the_same_cards_and_answers()
    {
        var events = CardFixtures.Read<RunEventResponse[]>("agent-cards.json");
        var run = RunReducer.Apply(RunView.Start(events[0].RunId), events);
        var reader = CardFixtures.Reader;
        var live = run.Messages.ToChatMessages(run.ToolCalls.ToDictionary(call => call.ToolCallId), run, cardReader: reader);
        var stored = CardFixtures.Read<MessageResponse[]>("agent-cards.messages.json").Select(MessageView.From).ToChatMessages(cardReader: reader);

        var cards = stored.AllTools().Where(tool => tool.Card is not null).ToList();
        cards.Should().HaveCount(6, "an answer to one card leaves the other cards of the same run in place");
        live.AllTools().Select(tool => (JsonSerializer.Serialize<CardSpec>(tool.Card!), tool.CardStatus?.Note))
            .Should().Equal(cards.Select(tool => (JsonSerializer.Serialize<CardSpec>(tool.Card!), tool.CardStatus?.Note)));
        var answered = cards.Single(tool => tool.Card is ChoicesSpec);
        answered.Card!.Title.Should().Be("[Sample report](https://example.test)");
        answered.CardStatus!.Note.Should().Be("You chose Returns.");
        cards.Should().OnlyContain(tool => !TurnLedger.Folds(tool) && ChatRows.Shape(tool, null) == ToolCardShape.Card);
    }

    [Fact]
    public void Sibling_cards_stay_open_in_the_client_after_one_is_answered()
    {
        var cards = CardFixtures.Draw(CardFixtures.Stored()).AllTools().Where(tool => tool.Card is not null).ToList();
        var answered = cards.Single(tool => tool.Card is ChoicesSpec);
        var sibling = cards.Single(tool => tool.Card is RepliesSpec);

        answered.CardStatus!.State.Should().Be(CardState.Answered);
        sibling.CardStatus!.State.Should().Be(CardState.Waiting);
        sibling.CardStatus.Note.Should().Be("Waiting for you");
        new CardViewModel(sibling, _ => Task.FromResult<string?>(null)).CanAnswer.Should().BeTrue();
    }

    [Fact]
    public void An_unknown_kind_shows_its_fallback_and_no_buttons()
    {
        var stored = CardFixtures.Stored();
        var first = stored[0].Parts[1];
        var result = new MessagePartResponse("tool_result")
        {
            ToolCallId = first.ToolCallId,
            Result = """{"kind":"later","title":"Sample title","fallback":"Read this text"}""",
        };
        var call = ToolCards.FromParts(new PartView(first.Kind, ToolCallId: first.ToolCallId, ToolName: first.ToolName),
            new PartView(result.Kind, Result: result.Result));
        var card = call.ToCard(new PartView(result.Kind, Result: result.Result));
        card.Card!.Title.Should().Be("Sample title");
        card.Card.Fallback.Should().Be("Read this text");
        var drawn = CardFixtures.Draw([stored[0] with { Parts = [first] }, stored[1] with { Parts = [result] }]).AllTools().Single();

        drawn.CardStatus!.State.Should().Be(CardState.NotShown);
        drawn.CardStatus.Note.Should().Be("This version of DroverHand cannot show this card. Answer by writing a message.");
        new CardViewModel(drawn, _ => throw new InvalidOperationException()).CanAnswer.Should().BeFalse();
    }

    [Fact]
    public void An_answer_by_another_person_and_a_later_message_have_different_states()
    {
        var messages = CardFixtures.Stored();
        var reader = new CardReader(Guid.NewGuid(), ReadOnly: false, IsShared: true, NameOf: _ => "Sample person");
        var answered = CardFixtures.Draw(messages, reader).AllTools().Single(tool => tool.Card is ChoicesSpec);
        answered.CardStatus!.Note.Should().Be("Sample person chose Returns.");

        var visible = CardFixtures.Draw(messages.Take(2), reader).AllTools().Single(tool => tool.Card is ChoicesSpec);
        visible.CardStatus!.State.Should().Be(CardState.ReadOnly);
        visible.CardStatus.Note.Should().Be("Only Sample person can answer this.");

        messages[^1] = messages[^1] with { Parts = [new MessagePartResponse("text") { Text = "A different message" }] };
        var closed = CardFixtures.Draw(messages, reader).AllTools().Single(tool => tool.Card is ChoicesSpec);
        closed.CardStatus!.Note.Should().Be("Closed. The conversation went on.");
    }

    [Fact]
    public void A_card_longer_than_500_characters_draws_from_its_stored_result()
    {
        const string Tool = "conversation.show";
        var choices = Enumerable.Range(1, 8).Select(index => $"{index} {new string('x', 90)}").ToArray();
        var card = new ChoicesSpec(choices, Multiple: false) { Title = "Long card", Fallback = "Choose one." };
        var stored = JsonSerializer.Serialize<CardSpec>(card, json);
        var callId = Guid.Parse("0196f1a0-0000-7000-8000-000000000199");
        stored.Length.Should().BeGreaterThan(500);

        var part = new PartView("tool_call", ToolCallId: callId, ToolName: Tool, Arguments: "{}");
        var result = new PartView("tool_result", ToolCallId: callId, Result: stored);
        var drawn = ToolCards.FromParts(part, result).ToCard(result);

        drawn.Card.Should().BeOfType<ChoicesSpec>().Which.Choices.Should().Equal(choices);
    }

    [Fact]
    public void A_card_in_read_only_work_uses_the_conversations_notice()
    {
        var card = CardFixtures.Stored().Take(2).Select(MessageView.From).ToChatMessages().AllTools().Single(tool => tool.Card is ChoicesSpec);

        card.CardStatus!.State.Should().Be(CardState.ReadOnly);
        card.CardStatus.Note.Should().BeNull();
    }

    /// <summary>One case per row of the spec's states table (agent-cards.md, 5). The words are written out here, not read from the constants.</summary>
    [Fact]
    public void Each_state_has_its_exact_words()
    {
        var stored = CardFixtures.Stored();
        var choices = CardFixtures.Waiting<ChoicesSpec>().Id;
        var form = CardFixtures.Waiting<FormSpec>().Id;
        var other = new CardReader(Guid.NewGuid(), ReadOnly: false, IsShared: true, NameOf: _ => "Sample person");

        string? Note<T>(IEnumerable<MessageResponse> messages, CardReader? reader = null) where T : CardSpec =>
            CardFixtures.Draw(messages, reader).AllTools().Single(tool => tool.Card is T).CardStatus!.Note;

        string? Answered<T>(CardAnswer answer, CardReader? reader = null) where T : CardSpec =>
            Note<T>([.. stored.Take(2), CardFixtures.PersonSays("Reply", answer)], reader);

        // Waiting, Closed, Not shown, Read only.
        Note<ChoicesSpec>(stored.Take(2)).Should().Be("Waiting for you");
        Note<ChoicesSpec>([.. stored.Take(2), CardFixtures.PersonSays("Something else")]).Should().Be("Closed. The conversation went on.");
        Note<ChoicesSpec>(stored.Take(2), other).Should().Be("Only Sample person can answer this.");

        // Answered: the four lines of the table.
        Answered<ChoicesSpec>(new(choices, [1])).Should().Be("You chose Returns.");
        Answered<ChoicesSpec>(new(choices, Text: "Stock as well")).Should().Be("You answered: Stock as well");
        Answered<ChoicesSpec>(new(choices, [1], "Stock as well")).Should().Be("You chose Returns and answered: Stock as well");
        Answered<FormSpec>(new(form, Values: new Dictionary<string, string> { ["day"] = "Monday" })).Should().Be("You sent this form.");

        // Answered by someone else: the three lines of the table.
        Answered<ChoicesSpec>(new(choices, [1]), other).Should().Be("Sample person chose Returns.");
        Answered<ChoicesSpec>(new(choices, Text: "Stock as well"), other).Should().Be("Sample person answered: Stock as well");
        Answered<FormSpec>(new(form, Values: new Dictionary<string, string> { ["day"] = "Monday" }), other).Should().Be("Sample person sent this form.");

        // Sending, Failed and Answered on another device belong to the view model.
        CardStates.Sending.Should().Be("Sending your answer.");
        CardStates.Failed("Try again later.").Should().Be("DroverHand could not send your answer. Try again later.");
        CardStates.AnsweredElsewhere.Should().Be("Answered on another device.");

        // Expired and Skipped are the words of an ask.person card (#544). Nothing in the conversation sets them yet.
        CardStates.Expired.Should().Be("Expired. The run ended before an answer.");
        CardStates.Skipped.Should().Be("You skipped this question.");
        CardStates.NotShown.Should().Be("This version of DroverHand cannot show this card. Answer by writing a message.");
    }

    [Fact]
    public void Bot_text_is_plain_text()
    {
        const string Link = "[x](https://e.example)";
        const string Bold = "**not bold** <b>not markup</b>";
        var cards = CardFixtures.Draw(CardFixtures.Sent(
            new RepliesSpec([Link, "Other"]) { Title = Link, Text = Bold, Fallback = Link },
            new ChoicesSpec([Link, Bold], Multiple: false) { Title = Link, Text = Link, Fallback = Link },
            new FormSpec([new CardField("name", Link, "text", true, null, null, null)]) { Title = Link, Fallback = Link },
            new ChecklistSpec([new CardItem(Link, "done")]) { Title = Link, Fallback = Link },
            new TableSpec([Link], [[Link]]) { Title = Link, Fallback = Link },
            new BoardSpec([new CardFigure(Link, Bold, null)], [new CardItem(Link, "done")], [new CardRow(Link, Link, null)])
            { Title = Link, Fallback = Link })).AllTools().Where(tool => tool.Card is not null).ToList();

        cards.Should().HaveCount(6);
        cards.Select(tool => tool.Card!.Title).Should().OnlyContain(title => title == Link);
        cards.Select(tool => tool.Card!.Fallback).Should().OnlyContain(text => text == Link);
        ((ChoicesSpec)cards[1].Card!).Choices.Should().Equal(Link, Bold);
        ((RepliesSpec)cards[0].Card!).Replies[0].Should().Be(Link);
        cards[0].Card!.Text.Should().Be(Bold);
        ((FormSpec)cards[2].Card!).Fields[0].Label.Should().Be(Link);
        ((ChecklistSpec)cards[3].Card!).Items[0].Label.Should().Be(Link);
        ((TableSpec)cards[4].Card!).Rows[0][0].Should().Be(Link);
        ((BoardSpec)cards[5].Card!).Rows![0].Value.Should().Be(Link);
    }

    /// <summary>
    /// The setting itself (<c>drover.conversation.work</c>, #863) is not in the code yet, so this holds the part that
    /// does not depend on it: a card is never a step of the ledger, so whichever of its three values hides the
    /// ledger's lines (one line, every step, nothing), the card is still a row of its own.
    /// </summary>
    [Fact]
    public void A_card_is_drawn_under_every_work_display_setting()
    {
        var work = ToolCards.FromParts(
            new PartView("tool_call", ToolCallId: Guid.NewGuid(), ToolName: "sandbox_run", Arguments: """{"command":"ls"}"""), null).ToCard();
        var messages = CardFixtures.Draw(CardFixtures.Stored().Take(2))
            .Select((message, index) => index == 0 ? message with { Tools = [work, .. message.Tools] } : message)
            .ToList();
        var turn = messages.Where(message => message.Tools.Count > 0).ToList();
        var steps = TurnLedger.Steps(turn);

        steps.Should().HaveCount(1, "only the command is a step");
        TurnLedger.Count(steps).Should().Be(1);
        TurnLedger.Label(steps[0]).Should().Be("Running a command");

        string[] settings = ["one-line", "every-step", "nothing"];
        foreach (var setting in settings)
        {
            // What each value leaves of the ledger. Not one of these lines can be a card.
            IReadOnlyList<string> ledgerLines = setting switch
            {
                "one-line" => [TurnLedger.Gist(steps)],
                "every-step" => [.. steps.Select(TurnLedger.Label)],
                _ => [],
            };
            ledgerLines.Should().NotContain(line => line.Contains("Sample", StringComparison.Ordinal), setting);
            var drawn = messages.AllTools().Where(tool => ChatRows.Shape(tool, null) == ToolCardShape.Card).ToList();
            drawn.Should().HaveCount(6, setting);
            drawn.Should().OnlyContain(tool => !TurnLedger.Folds(tool), setting);
        }
    }

    #endregion
}
