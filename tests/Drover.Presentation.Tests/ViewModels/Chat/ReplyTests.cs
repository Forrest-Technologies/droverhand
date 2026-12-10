namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class ReplyTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly Guid person = Guid.NewGuid();

    #endregion

    #region Public Methods

    [Fact]
    public void A_messages_menu_is_in_the_order_of_the_alphabet_with_deleting_last()
    {
        var message = new ChatMessage(Guid.NewGuid().ToString(), false, "Words")
        {
            MayReply = true,
            MayAnother = true,
            MayChangeText = true,
            MayDelete = true,
        };

        ChatRows.MessageActions(message, true, true, true, true, canReply: true).Should().Equal(
            MessageAction.Copy, MessageAction.EditText, MessageAction.Reply, MessageAction.AnotherReply, MessageAction.Delete);
    }

    [Fact]
    public void Reply_is_offered_on_a_reply_and_on_the_persons_own_message()
    {
        bool[] sides = [true, false];
        foreach (var own in sides)
        {
            var message = new ChatMessage(Guid.NewGuid().ToString(), own, "Words") { MayReply = true };
            ChatRows.MessageActions(message, true, true, true, true, canReply: true).Should().Equal(MessageAction.Copy, MessageAction.Reply);
        }
    }

    [Fact]
    public void Reply_is_left_out_on_a_streaming_pending_or_withheld_message_and_while_editing()
    {
        var ready = new ChatMessage(Guid.NewGuid().ToString(), true, "Words") { MayReply = true };
        ChatMessage[] unavailable =
            [ready with { Streaming = true }, ready with { Pending = true }, ready with { MayReply = false }];
        foreach (var message in unavailable)
        {
            ChatRows.MessageActions(message, true, true, true, true, canReply: true).Should().NotContain(MessageAction.Reply);
        }

        ChatRows.MessageActions(ready, true, true, true, true, canReply: true, editing: true).Should().NotContain(MessageAction.Reply);
    }

    [Fact]
    public void Reply_is_left_out_on_handed_work()
    {
        var message = new ChatMessage(Guid.NewGuid().ToString(), false, "Words") { MayReply = true };
        ChatRows.MessageActions(message, false, false, false, false).Should().NotContain(MessageAction.Reply);
    }

    [Fact]
    public void A_quote_of_the_readers_own_message_says_you_even_when_the_source_is_gone()
    {
        var quote = Draw(Source(), Guid.NewGuid())[^1].Quote!;
        quote.Author.Should().Be("You");
        quote.Reachable.Should().BeFalse();
    }

    [Fact]
    public void Choosing_reply_sets_the_composer_quote_and_focuses_the_field()
    {
        var composer = new ComposerViewModel();
        var focused = 0;
        composer.FocusRequested += () => focused++;
        var first = new QuoteView("Sample bot", "Earlier", null, Guid.NewGuid().ToString(), true);
        composer.Reply(first);
        composer.Quote.Should().Be(first);
        var next = first with { Text = "Another" };
        composer.Reply(next);
        composer.Quote.Should().Be(next);
        focused.Should().Be(2);
    }

    [Fact]
    public void Escape_in_an_empty_field_removes_the_quote()
    {
        var composer = Draft();
        composer.Escape().Should().BeFalse();
        composer.Text = string.Empty;
        composer.Escape().Should().BeTrue();
        composer.Quote.Should().BeNull();
    }

    [Fact]
    public async Task Sending_clears_the_quote_and_a_failed_send_keeps_it()
    {
        var composer = Draft();
        var quote = composer.Quote;
        composer.OnSend = _ => Task.FromResult(false);
        await composer.Send();
        composer.Quote.Should().Be(quote);
        composer.Text.Should().Be("Reply words");
        composer.OnSend = _ => Task.FromResult(true);
        await composer.Send();
        composer.Quote.Should().BeNull();
        composer.Text.Should().BeEmpty();
    }

    [Fact]
    public void Opening_another_conversation_clears_the_quote()
    {
        var composer = Draft();
        composer.OpenConversation();
        composer.Quote.Should().BeNull();
    }

    [Fact]
    public void A_sent_reply_shows_the_quote_live_and_after_reload()
    {
        var source = Source();
        var reply = Reply(source.Id);
        var reader = new CardReader(person, false, false);
        MessageResponse[] stored = [source, reply];
        var reopened = stored.Select(MessageView.From).ToChatMessages(cardReader: reader);
        var runId = Guid.NewGuid();
        RunEventResponse[] events =
        [
            new(1, runId, RunEventTypes.MessageDelivered, JsonSerializer.Serialize(new MessageDelivered(source), json), DateTimeOffset.UnixEpoch),
            new(2, runId, RunEventTypes.MessageDelivered, JsonSerializer.Serialize(new MessageDelivered(reply), json), DateTimeOffset.UnixEpoch),
        ];
        var run = RunReducer.Apply(RunView.Start(runId), events);
        var live = run.Messages.ToChatMessages(cardReader: reader);
        live[^1].Quote.Should().Be(reopened[^1].Quote);
        live[^1].Quote!.Reachable.Should().BeTrue();
    }

    [Fact]
    public void A_bots_quote_is_drawn_and_links_to_its_source_live_and_after_reload()
    {
        var source = Source();
        var answer = Reply(source.Id) with { Role = "assistant", ThreadId = source.ThreadId };
        var reader = new CardReader(person, false, false);
        var reopened = new[] { source, answer }.Select(MessageView.From).ToChatMessages(cardReader: reader);
        var runId = Guid.NewGuid();
        RunEventResponse[] events =
        [
            new(1, runId, RunEventTypes.MessageDelivered, JsonSerializer.Serialize(new MessageDelivered(source), json), DateTimeOffset.UnixEpoch),
            new(2, runId, RunEventTypes.MessageCompleted, JsonSerializer.Serialize(new MessageCompleted(answer), json), DateTimeOffset.UnixEpoch),
        ];

        var live = RunReducer.Apply(RunView.Start(runId), events).Messages.ToChatMessages(cardReader: reader);
        live[^1].FromPerson.Should().BeFalse();
        live[^1].Quote.Should().Be(reopened[^1].Quote);
        live[^1].Quote.Should().Be(new QuoteView("You", "Earlier words", null, source.Id.ToString(), true));
    }

    [Fact]
    public void A_quote_of_an_earlier_version_or_a_deleted_message_says_so()
    {
        var old = Guid.NewGuid();
        var source = Source() with { Versions = [old] };
        Draw(source, old)[^1].Quote!.Note.Should().Be("From an earlier version");
        Draw(source, Guid.NewGuid())[^1].Quote!.Note.Should().Be("Not in this conversation any more");
    }

    #endregion

    #region Private Methods

    private static ComposerViewModel Draft() => new()
    {
        Text = "Reply words",
        Quote = new("Sample bot", "Earlier", null, Guid.NewGuid().ToString(), true),
    };

    private static MessageResponse Source() => new(Guid.NewGuid(), Guid.NewGuid(), 1, "user", null,
        [new MessagePartResponse("text") { Text = "Earlier words" }], DateTimeOffset.UnixEpoch, AuthorUserId: person);

    private static MessageResponse Reply(Guid id) => new(Guid.NewGuid(), Guid.NewGuid(), 2, "user", null,
        [new MessagePartResponse("quote") { Text = "Earlier words", Author = "Sample person", QuotedMessageId = id, QuotedAuthorUserId = person },
            new MessagePartResponse("text") { Text = "My reply" }], DateTimeOffset.UnixEpoch);

    private static IReadOnlyList<ChatMessage> Draw(MessageResponse source, Guid id)
    {
        MessageResponse[] stored = [source, Reply(id)];
        return stored.Select(MessageView.From).ToChatMessages(cardReader: new(person, false, false));
    }

    #endregion
}
