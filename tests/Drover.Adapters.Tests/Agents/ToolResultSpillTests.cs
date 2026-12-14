namespace Drover.Adapters.Tests.Agents;

public sealed class ToolResultSpillTests
{
    #region Acceptance

    [Fact]
    public void A_long_result_keeps_its_opening_and_end_and_names_the_reader()
    {
        var text = $"{new string('a', 7_000)}{new string('m', 20_000)}{new string('z', 3_000)}";
        var message = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c9", text)]);

        var note = (string)ToolResultSpill.Spill(message, 24_000).Contents.OfType<FunctionResultContent>().Single().Result!;

        note.Should().StartWith("[This result is 30,000 characters long. Its first 6,000 and last 2,000 characters are shown. Read the rest with tool_result_read and id \"c9\"");
        note.Should().Contain($"\n{new string('a', 6_000)}\n[... 22,000 characters left out ...]\n{new string('z', 2_000)}");
        note.Should().NotContain(new string('m', 10));
    }

    [Fact]
    public void The_same_result_is_always_shown_the_same_way()
    {
        var message = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c1", JsonSerializer.SerializeToElement(new string('x', 40_000)))]);

        var first = (string)ToolResultSpill.Spill(message, 24_000).Contents.OfType<FunctionResultContent>().Single().Result!;
        var second = (string)ToolResultSpill.Spill(message.Clone(), 24_000).Contents.OfType<FunctionResultContent>().Single().Result!;

        second.Should().Be(first);
    }

    [Fact]
    public void A_short_result_and_a_zero_limit_leave_the_message_as_it_was()
    {
        var shortMessage = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c1", new string('x', 24_000))]);
        var longMessage = new ChatMessage(ChatRole.Tool, [new FunctionResultContent("c2", new string('x', 50_000))]);

        ToolResultSpill.Spill(shortMessage, 24_000).Should().BeSameAs(shortMessage);
        ToolResultSpill.Spill(longMessage, 0).Should().BeSameAs(longMessage);
    }

    #endregion
}
