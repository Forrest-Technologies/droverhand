namespace Drover.Adapters.Tests.Agents;

public sealed class EarlierToolResultsTests
{
    #region Acceptance

    [Fact]
    public void A_long_result_keeps_its_opening_and_says_it_was_cut()
    {
        var text = $"{new string('a', 600)}{new string('b', 3_000)}";
        var message = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c1", JsonSerializer.SerializeToElement(new { rows = text }))]);

        var shortened = EarlierToolResults.Shorten(message, 2_000);

        var result = shortened.Contents.OfType<FunctionResultContent>().Single();
        result.CallId.Should().Be("c1");
        var note = result.Result.Should().BeOfType<string>().Subject;
        note.Should().StartWith("[This result is from an earlier turn. It was 3,611 characters long; only the first 500 are shown.");
        note.Should().Contain("{\"rows\":\"aaaa").And.NotContain("b");
        message.Contents.OfType<FunctionResultContent>().Single().Result.Should().BeOfType<JsonElement>("the given message is not changed");
    }

    [Fact]
    public void A_short_result_and_a_zero_limit_leave_the_message_as_it_was()
    {
        var shortMessage = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c1", JsonSerializer.SerializeToElement(new { count = 4 }))]);
        var longMessage = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c2", new string('x', 5_000))]);

        EarlierToolResults.Shorten(shortMessage, 2_000).Should().BeSameAs(shortMessage);
        EarlierToolResults.Shorten(longMessage, 0).Should().BeSameAs(longMessage);
    }

    [Fact]
    public void A_text_result_is_cut_without_its_quotes_and_an_error_stays_an_error()
    {
        var error = new InvalidOperationException("Tool execution failed.");
        var message = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c1", JsonSerializer.SerializeToElement(new string('x', 900))) { Exception = error }]);

        var result = EarlierToolResults.Shorten(message, 400).Contents.OfType<FunctionResultContent>().Single();

        result.Exception.Should().BeSameAs(error);
        ((string)result.Result!).Should().Contain("It was 900 characters long; only the first 400 are shown.").And.EndWith($"\n{new string('x', 400)}");
    }

    #endregion
}
