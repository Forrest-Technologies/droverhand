namespace Drover.Engine.Tests.Runs;

public sealed class RepeatedToolResultsTests
{
    #region Public Methods

    [Fact]
    public void Repeated_polling_keeps_recent_messages_and_saves_input_before_the_context_is_full()
    {
        var payload = JsonSerializer.SerializeToElement(new string('x', 4000));
        var arguments = JsonElement.Parse("{}");
        List<ModelChatMessage> messages = [new("user", [new ModelText("Check progress.")])];
        var fullInput = TokenEstimate.Message(messages[0]);
        var foldedInput = fullInput;
        foreach (var index in Enumerable.Range(1, 10))
        {
            var id = $"call{index}";
            var call = new ModelToolCall(id, "progress", arguments);
            messages.Add(new("assistant", [new ModelReasoning("Check again."), call]));
            messages.Add(new("tool", [new ModelToolResult(id, payload)]));
            var turn = new ModelChatRequest(messages, new());
            fullInput += TokenEstimate.Request(turn);
            foldedInput += TokenEstimate.Request(RepeatedToolResults.Fold(turn, 6));
        }

        var request = new ModelChatRequest(messages, new());
        var fit = RepeatedToolResults.Fold(request, 6);
        var results = fit.Messages.SelectMany(message => message.Contents).OfType<ModelToolResult>().ToList();

        foldedInput.Should().BeLessThan(fullInput * 52 / 100);
        results.Should().HaveCount(10);
        results.Take(7).Select(result => result.Result.GetString()).Should()
            .OnlyContain(text => text!.Contains("identical", StringComparison.Ordinal));
        fit.Messages.TakeLast(6).Should().Equal(messages.TakeLast(6));
        fit.Messages.Where(message => message.Role != "tool").Should()
            .Equal(messages.Where(message => message.Role != "tool"));
        messages.SelectMany(message => message.Contents).OfType<ModelToolResult>()
            .Should().OnlyContain(result => result.Result.Equals(payload));
        TokenEstimate.Request(fit).Should().BeLessThan(TokenEstimate.Request(request) / 3);
    }

    [Fact]
    public void Only_unambiguous_identical_successive_exchanges_are_folded()
    {
        var payload = JsonSerializer.SerializeToElement(new string('x', 4000));
        var first = new ModelToolCall("one", "check", JsonElement.Parse("{}"));
        var second = first with { CallId = "two" };
        var result = new ModelToolResult("two", payload);
        ModelChatMessage[] earlier =
        [
            new("assistant", [first]),
            new("tool", [new ModelToolResult("one", payload)]),
        ];

        void Unchanged(ModelToolCall call, ModelToolResult response, params ModelChatMessage[] between)
        {
            var request = new ModelChatRequest(
                [.. earlier, .. between, new("assistant", [call]), new("tool", [response])], new());
            RepeatedToolResults.Fold(request, 1).Should().BeSameAs(request);
        }

        Unchanged(second with { Name = "other" }, result);
        Unchanged(second with { Arguments = JsonElement.Parse("""{"page":2}""") }, result);
        Unchanged(second, result with { Result = JsonSerializer.SerializeToElement(new string('y', 4000)) });
        Unchanged(second, result with { HasError = true });
        Unchanged(second, result with { CallId = "wrong" });
        Unchanged(second, result with { Citations = [new ModelCitation("Source", null)] });
        Unchanged(first, result with { CallId = "one" });
        Unchanged(second, result, new ModelChatMessage("user", [new ModelText("Check again.")]));
        earlier[0] = new("assistant", [first, first with { CallId = "parallel" }]);
        Unchanged(second, result);
    }

    #endregion
}
