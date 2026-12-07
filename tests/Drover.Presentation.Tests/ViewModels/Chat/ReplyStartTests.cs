namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>
/// A reply being written has a start the list can take the reader to once, so they begin reading at its top
/// instead of being carried along by its last word.
/// </summary>
public sealed class ReplyStartTests
{
    #region Public Methods

    [Fact]
    public void A_reply_being_written_starts_at_the_message_that_holds_its_words()
    {
        var run = Guid.CreateVersion7();
        var list = List(
            new ChatMessage("asked", true, "Question"),
            new ChatMessage("tools", false, string.Empty, Streaming: true) { RunId = run },
            new ChatMessage("words", false, "The answer so far", Streaming: true) { RunId = run });

        list.ReplyStart.Should().Be((run.ToString(), "words"));
    }

    [Fact]
    public void Nothing_starts_before_a_word_has_arrived_or_after_the_reply_is_whole()
    {
        List(new ChatMessage("asked", true, "Question"), new ChatMessage("tools", false, string.Empty, Streaming: true))
            .ReplyStart.Should().BeNull();
        List(new ChatMessage("asked", true, "Question"), new ChatMessage("done", false, "Whole answer"))
            .ReplyStart.Should().BeNull();
    }

    #endregion

    #region Private Methods

    private static MessageListViewModel List(params ChatMessage[] messages)
    {
        var list = new MessageListViewModel { BotName = "Sample bot", Messages = messages };
        list.Update();
        return list;
    }

    #endregion
}
