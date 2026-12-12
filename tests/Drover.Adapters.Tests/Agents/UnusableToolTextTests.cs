namespace Drover.Adapters.Tests.Agents;

public sealed class UnusableToolTextTests
{
    #region Private Fields

    private const string Replacement = "[The model returned an unusable tool request.]";

    private const string Envelope = """
        <｜DSML｜calls>
        <｜DSML｜invoke name="sandbox.run">
        <｜DSML｜parameter name="command" string="true">ls -la</｜DSML｜parameter>
        </｜DSML｜invoke>
        </｜DSML｜calls>
        """;

    #endregion

    #region Tests

    [Fact]
    public async Task A_chunked_tool_request_never_streams_raw_protocol_text()
    {
        var updates = new[]
        {
            Update("Before.\n<\uFF5CDSML\uFF5Cinvoke name=\"browser\" string=\"true\">x</\uFF5CDSML\uFF5Cparameter>"),
            Update("</\uFF5CDSML\uFF5Cinvoke> <\uFF5CDSML\uFF5Cinvoke name=\"sandbox_run\"><\uFF5CDSML\uFF5Cparameter name=\"command\">ls"),
            Update(" -la</\uFF5CDSML\uFF5Cparameter>\n</\uFF5CDSML\uFF5Cinvoke>\n</\uFF5CDSML\uFF5Ccalls>\nAfter."),
            new ChatResponseUpdate(ChatRole.Assistant, []) { MessageId = "message-1", FinishReason = ChatFinishReason.Stop },
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("list files");
        var pieces = streamed.SelectMany(update => update.Contents).OfType<TextContent>().Select(content => content.Text).ToList();

        pieces.Should().OnlyContain(text => !text.Contains("DSML", StringComparison.Ordinal));
        string.Concat(pieces).Should().Be($"Before.\n{Replacement}\nAfter.");
        streamed.SelectMany(update => update.Contents).OfType<FunctionCallContent>().Should().BeEmpty();
    }

    [Fact]
    public async Task A_complete_envelope_stays_intact_for_the_existing_retry_presentation()
    {
        var response = new ChatResponse(new ChatMessage(ChatRole.Assistant, [new TextContent(Envelope)]));
        using var client = new UnusableToolText(new ResponseClient(response));

        var sanitized = await client.Ask("list files");

        sanitized.Text.Should().Be(Envelope);
        sanitized.Messages.SelectMany(message => message.Contents).OfType<FunctionCallContent>().Should().BeEmpty();
    }

    [Fact]
    public async Task An_unclosed_invoke_that_could_be_prose_stays_unchanged()
    {
        const string Unclosed = "<|DSML|invoke name=\"sandbox.run\"><|DSML|parameter name=\"command\">ls";
        var updates = new[]
        {
            Update(Unclosed),
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("list files");

        streamed.ToChatResponse().Text.Should().Be(Unclosed);
    }

    [Fact]
    public async Task A_real_tool_call_beside_orphaned_markup_stays_a_real_tool_call()
    {
        var call = new FunctionCallContent("call-1", "lookup", new Dictionary<string, object?>());
        var updates = new[]
        {
            new ChatResponseUpdate(
                ChatRole.Assistant,
                [new TextContent("<|DSML|invoke name=\"broken\"></|DSML|invoke></|DSML|calls>"), call])
            {
                MessageId = "message-1",
                FinishReason = ChatFinishReason.ToolCalls,
            },
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("use the tool");

        streamed.ToChatResponse().Text.Should().Be(Replacement);
        streamed.SelectMany(update => update.Contents).OfType<FunctionCallContent>().Should().ContainSingle()
            .Which.Should().BeSameAs(call);
        Replacement.Should().NotContain("No tool ran");
    }

    [Fact]
    public async Task A_quoted_code_example_stays_unchanged()
    {
        var quoted = $"Here is the format:\n\n```xml\n{Envelope}\n```";
        var response = new ChatResponse(new ChatMessage(ChatRole.Assistant, [new TextContent(quoted)]));
        using var client = new UnusableToolText(new ResponseClient(response));

        var sanitized = await client.Ask("show the format");

        sanitized.Text.Should().Be(quoted);
    }

    [Fact]
    public async Task An_inline_code_example_and_a_false_invoke_prefix_stay_unchanged()
    {
        const string Text = "`<|DSML|invoke name=\"sample\"></|DSML|invoke>` and <|DSML|invoked prose";
        var response = new ChatResponse(new ChatMessage(ChatRole.Assistant, [new TextContent(Text)]));
        using var client = new UnusableToolText(new ResponseClient(response));

        var sanitized = await client.Ask("show the format");

        sanitized.Text.Should().Be(Text);
    }

    [Fact]
    public async Task A_double_backtick_example_with_a_single_backtick_stays_unchanged_across_updates()
    {
        const string Text = "Before ``a ` literal <|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>`` after";
        var updates = new[]
        {
            Update("Before `"),
            Update("`a ` literal <|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>`"),
            Update("` after"),
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("show the format");

        streamed.ToChatResponse().Text.Should().Be(Text);
    }

    [Fact]
    public async Task A_tilde_fenced_example_stays_unchanged_across_updates()
    {
        const string Text = "~~~xml\n<|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>\n~~~\nAfter";
        var updates = new[]
        {
            Update("~~"),
            Update("~xml\n<|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>\n~"),
            Update("~~\nAfter"),
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("show the format");

        streamed.ToChatResponse().Text.Should().Be(Text);
    }

    [Fact]
    public async Task A_tilde_fence_with_text_after_a_delimiter_run_does_not_close_early()
    {
        const string Text = "~~~\n~~~ not a closer\n<|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>\n~~~";
        var updates = new[]
        {
            Update("~~~\n~~"),
            Update("~ "),
            Update("not a closer\n<|DSML|invoke name=\"sample\"></|DSML|invoke></|DSML|calls>\n~~~"),
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("show the format");

        streamed.ToChatResponse().Text.Should().Be(Text);
    }

    [Fact]
    public async Task Ordinary_text_ending_in_a_less_than_sign_keeps_its_order()
    {
        var updates = new[]
        {
            new ChatResponseUpdate(ChatRole.Assistant, [new TextContent("one <"), new UsageContent(new UsageDetails())])
            {
                MessageId = "message-1",
                FinishReason = ChatFinishReason.Stop,
            },
        };
        using var client = new UnusableToolText(new StreamingClient(updates));

        var streamed = await client.StreamToEnd("compare");

        streamed.ToChatResponse().Text.Should().Be("one <");
        streamed.Single().Contents.Should().SatisfyRespectively(
            content => content.Should().BeOfType<TextContent>(),
            content => content.Should().BeOfType<TextContent>(),
            content => content.Should().BeOfType<UsageContent>());
    }

    #endregion

    #region Private Methods

    private static ChatResponseUpdate Update(string text) =>
        new(ChatRole.Assistant, [new TextContent(text)]) { MessageId = "message-1" };

    #endregion

    #region Nested Types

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

    private sealed class ResponseClient(ChatResponse response) : IChatClient
    {
        #region Interface Implementations

        public Task<ChatResponse> GetResponseAsync(
            IEnumerable<ChatMessage> messages,
            ChatOptions? options = null,
            CancellationToken cancellationToken = default) =>
            Task.FromResult(response);

        public async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(
            IEnumerable<ChatMessage> messages,
            ChatOptions? options = null,
            [EnumeratorCancellation] CancellationToken cancellationToken = default)
        {
            await Task.CompletedTask;
            yield break;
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
