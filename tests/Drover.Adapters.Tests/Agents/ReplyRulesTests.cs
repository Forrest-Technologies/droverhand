namespace Drover.Adapters.Tests.Agents;

public sealed class ReplyRulesTests
{
    #region Tests

    [Fact]
    public async Task A_stream_without_reply_rules_keeps_each_update_and_checks_tool_arguments()
    {
        var text = new ChatResponseUpdate(ChatRole.Assistant, [new TextContent("one")])
        {
            MessageId = "message-1",
        };
        var call = new FunctionCallContent(
            "call-1",
            "lookup",
            new Dictionary<string, object?> { ["private"] = "remove" });
        var tool = new ChatResponseUpdate(ChatRole.Assistant, [call])
        {
            MessageId = "message-1",
            FinishReason = ChatFinishReason.ToolCalls,
        };
        var governor = new RecordingGovernor(holdsReplies: false);
        using var client = new ReplyRules(new StreamingClient([text, tool]), governor);
        using var cancellation = new CancellationTokenSource();

        var updates = await Collect(client, cancellation.Token);

        updates.Should().HaveCount(2);
        updates[0].Should().BeSameAs(text);
        updates[1].Should().BeSameAs(tool);
        updates[0].Contents.Should().ContainSingle().Which.Should().BeSameAs(text.Contents[0]);
        ((JsonElement)call.Arguments!["safe"]!).GetString().Should().Be("left");
        call.Arguments.Should().NotContainKey("private");
        governor.Calls.Should().ContainSingle().Which.Should().Be(("call-1", "lookup"));
        governor.RuledReplies.Should().BeEmpty();
        governor.Tokens.Should().OnlyContain(token => token == cancellation.Token);
    }

    [Fact]
    public async Task A_held_stream_rules_complete_text_and_reasoning_and_keeps_non_text_in_order()
    {
        var createdAt = DateTimeOffset.Parse("2026-12-11T12:30:00Z");
        var raw = new object();
        var first = new ChatResponseUpdate(ChatRole.Assistant, [])
        {
            AuthorName = "bot",
            CreatedAt = createdAt,
            MessageId = "message-1",
            ModelId = "model-1",
            RawRepresentation = raw,
            ResponseId = "response-1",
        };
        var call = new FunctionCallContent(
            "call-1",
            "lookup",
            new Dictionary<string, object?> { ["private"] = "remove" });
        var second = new ChatResponseUpdate(
            ChatRole.Assistant,
            [new TextContent("one "), new TextReasoningContent("reason "), call, new TextContent("two")])
        {
            MessageId = "message-1",
        };
        var usage = new UsageContent(new UsageDetails { InputTokenCount = 3, OutputTokenCount = 2 });
        var third = new ChatResponseUpdate(ChatRole.Assistant, [usage])
        {
            FinishReason = ChatFinishReason.Stop,
            MessageId = "message-1",
        };
        var fourth = new ChatResponseUpdate(ChatRole.Assistant, [new TextReasoningContent("done")])
        {
            MessageId = "message-1",
        };
        var governor = new RecordingGovernor(holdsReplies: true);
        using var client = new ReplyRules(new StreamingClient([first, second, third, fourth]), governor);
        using var cancellation = new CancellationTokenSource();

        var updates = await Collect(client, cancellation.Token);

        updates.Should().HaveCount(5);
        updates.Skip(1).Should().Equal(first, second, third, fourth);
        updates[0].Should().NotBeSameAs(first);
        updates[0].AuthorName.Should().Be("bot");
        updates[0].CreatedAt.Should().Be(createdAt);
        updates[0].MessageId.Should().Be("message-1");
        updates[0].ModelId.Should().Be("model-1");
        updates[0].ResponseId.Should().Be("response-1");
        updates[0].Contents.Should().SatisfyRespectively(
            content => content.Should().BeOfType<TextReasoningContent>().Which.Text.Should().Be("[reason done]"),
            content => content.Should().BeOfType<TextContent>().Which.Text.Should().Be("[one two]"));
        updates[1].Should().BeSameAs(first);
        first.RawRepresentation.Should().BeSameAs(raw);
        first.Contents.Should().BeEmpty();
        second.Contents.Should().ContainSingle().Which.Should().BeSameAs(call);
        third.Contents.Should().ContainSingle().Which.Should().BeSameAs(usage);
        fourth.Contents.Should().BeEmpty();
        ((JsonElement)call.Arguments!["safe"]!).GetString().Should().Be("left");
        call.Arguments.Should().NotContainKey("private");
        governor.RuledReplies.Should().Equal("reason done", "one two");
        governor.Calls.Should().ContainSingle().Which.Should().Be(("call-1", "lookup"));
        governor.Tokens.Should().OnlyContain(token => token == cancellation.Token);
    }

    [Fact]
    public async Task Cancellation_reaches_the_inner_stream_before_an_update_is_returned()
    {
        var update = new ChatResponseUpdate(ChatRole.Assistant, [new TextContent("unseen")]);
        var governor = new RecordingGovernor(holdsReplies: false);
        using var client = new ReplyRules(new StreamingClient([update]), governor);
        using var cancellation = new CancellationTokenSource();
        await cancellation.CancelAsync();
        var act = () => Collect(client, cancellation.Token);

        await act.Should().ThrowAsync<OperationCanceledException>();
        governor.Tokens.Should().OnlyContain(token => token == cancellation.Token);
    }

    #endregion

    #region Private Methods

    private static async Task<List<ChatResponseUpdate>> Collect(
        ReplyRules client,
        CancellationToken cancellationToken)
    {
        List<ChatResponseUpdate> updates = [];

        await foreach (var update in client.GetStreamingResponseAsync([], cancellationToken: cancellationToken))
        {
            updates.Add(update);
        }

        return updates;
    }

    #endregion

    #region Nested Types

    private sealed class RecordingGovernor(bool holdsReplies) : IRunGovernor
    {
        #region Properties

        public List<(string CallId, string ToolName)> Calls { get; } = [];

        public List<string> RuledReplies { get; } = [];

        public List<CancellationToken> Tokens { get; } = [];

        #endregion

        #region Interface Implementations

        public Task<ToolGateDecision> Decide(ToolCallRequest toolCall, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ToolOutcome> InvokeTool(ToolCallRequest toolCall, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ChildRun> BeginChildRun(DelegationRequest request, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ChildRunReport> RunChildRun(ChildRun child, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ToolOutcome> CompleteChildRun(
            ChildRun child,
            ChildRunReport report,
            CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task RecordUsage(ModelUsage usage, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public JsonElement Redact(JsonElement value) => value;

        public Task<bool> HoldsReplies(CancellationToken cancellationToken)
        {
            Tokens.Add(cancellationToken);
            return Task.FromResult(holdsReplies);
        }

        public Task<string> RuleOnReply(string text, CancellationToken cancellationToken)
        {
            Tokens.Add(cancellationToken);
            RuledReplies.Add(text);
            return Task.FromResult($"[{text}]");
        }

        public Task<JsonElement> RuleOnCallArguments(
            string callId,
            string toolName,
            JsonElement arguments,
            CancellationToken cancellationToken)
        {
            Tokens.Add(cancellationToken);
            Calls.Add((callId, toolName));
            return Task.FromResult(JsonSerializer.SerializeToElement(new { safe = "left" }));
        }

        #endregion
    }

    private sealed class StreamingClient(IReadOnlyList<ChatResponseUpdate> updates) : IChatClient
    {
        #region Interface Implementations

        public Task<ChatResponse> GetResponseAsync(
            IEnumerable<ChatMessage> messages,
            ChatOptions? options = null,
            CancellationToken cancellationToken = default) =>
            Task.FromResult(updates.ToChatResponse());

        public async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(
            IEnumerable<ChatMessage> messages,
            ChatOptions? options = null,
            [EnumeratorCancellation] CancellationToken cancellationToken = default)
        {
            await Task.CompletedTask;

            foreach (var update in updates)
            {
                cancellationToken.ThrowIfCancellationRequested();
                yield return update;
            }
        }

        public object? GetService(Type serviceType, object? serviceKey = null) =>
            serviceKey is null && serviceType.IsInstanceOfType(this) ? this : null;

        public void Dispose()
        {
        }

        #endregion
    }

    #endregion
}
