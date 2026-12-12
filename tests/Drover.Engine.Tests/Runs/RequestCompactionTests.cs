namespace Drover.Engine.Tests.Runs;

public sealed class RequestCompactionTests
{
    #region Public Methods

    [Fact]
    public void A_short_reply_is_kept_when_the_omission_notice_would_make_the_request_larger()
    {
        var request = new ModelChatRequest([
            new("user", [new ModelText("Start")]),
            new("assistant", [new ModelText("OK")]),
            new("user", [new ModelText("Continue")]),
        ], new());
        var raw = TokenEstimate.Request(request);

        var (given, estimate) = RequestCompaction.FitAndEstimate(request, "sample", raw + 1, 5, 1, 1, raw);

        given.Should().BeSameAs(request);
        estimate.Should().Be(raw);
    }

    [Theory]
    [InlineData("""{"key":"你好 🌍 café"}""")]
    [InlineData("""["\uD83C\uDF0D", "\n", "a b", 1.20e-03, null]""")]
    [InlineData("true")]
    [InlineData("\"quoted text\"")]
    public void Json_estimates_match_the_original_spelling_including_quotes_and_escapes(string json)
    {
        using var document = JsonDocument.Parse(json);
        var value = document.RootElement;

        TokenEstimate.JsonLength(value).Should().Be(value.GetRawText().Length);
        TokenEstimate.Json(value).Should().Be(TokenEstimate.Text(value.GetRawText()));
    }

    [Fact]
    public void The_recent_window_keeps_the_entire_parallel_tool_exchange()
    {
        var args = JsonSerializer.SerializeToElement(new { });
        var data = JsonSerializer.SerializeToElement(new string('x', 1_000));
        var request = new ModelChatRequest([
            new("user", [new ModelText("Start")]),
            new("assistant", [new ModelText(new string('a', 2_000))]),
            new("user", [new ModelText("Compare the two files")]),
            new("assistant", [
                new ModelReasoning("Compare", ProtectedData: "signature"),
                new ModelToolCall("one", "read", args),
                new ModelToolCall("two", "read", args),
            ]),
            new("tool", [new ModelToolResult("one", data)]),
            new("tool", [new ModelToolResult("two", data)]),
        ], new());

        var compact = RequestCompaction.Fit(request, "sample", 1_000, 50, 1, 1);

        compact.Messages.TakeLast(3).Should().Equal(request.Messages.TakeLast(3));
        compact.Messages.Should().NotContain(request.Messages[1]);
    }

    [Fact]
    public void A_pasted_context_heading_does_not_pin_an_old_message()
    {
        var request = new ModelChatRequest([
            new("user", [new ModelText("Start")]),
            new("user", [new ModelText($"[Project files]\n{new string('x', 4_000)}")]),
            new("user", [new ModelText("Continue")]),
        ], new());

        var compact = RequestCompaction.Fit(request, "sample", 300, 50, 1, 1);

        compact.Messages.Should().Contain(request.Messages[0]).And.Contain(request.Messages[2])
            .And.NotContain(request.Messages[1]);
    }

    [Fact]
    public void Estimating_a_large_result_does_not_allocate_a_copy_of_the_json()
    {
        var result = JsonSerializer.SerializeToElement(new string('x', 100_000));
        var request = new ModelChatRequest([new("tool", [new ModelToolResult("one", result)])], new());
        var expected = TokenEstimate.Request(request);
        var start = GC.GetAllocatedBytesForCurrentThread();
        var estimate = TokenEstimate.Request(request);
        var allocated = GC.GetAllocatedBytesForCurrentThread() - start;

        estimate.Should().Be(expected);
        allocated.Should().BeLessThan(10_000);
    }

    [Fact]
    public void Oversized_history_loses_a_tool_exchange_together_and_keeps_the_original_transcript()
    {
        var options = new ModelChatOptions { Instructions = "Follow the rules.", MaxOutputTokens = 50 };
        var request = new ModelChatRequest([
            new("user", [new ModelText("Original task")]),
            new("assistant", [new ModelToolCall("one", "lookup", JsonSerializer.SerializeToElement(new { }))]),
            new("tool", [new ModelToolResult("one", JsonSerializer.SerializeToElement(new string('x', 4000)))]),
            new("user", [new ModelText("Continue")]),
        ], options);

        var compact = RequestCompaction.Fit(request, "sample", 300, 50, 1, 1);

        compact.Messages.Should().Contain(request.Messages[0]).And.Contain(request.Messages[3]);
        compact.Messages.SelectMany(message => message.Contents).OfType<ModelToolResult>().Single().Result.GetString().Should().Contain("left out");
        compact.Options.Should().BeSameAs(options);
        request.Messages.Should().HaveCount(4);
    }

    [Fact]
    public void A_fitting_request_passes_unchanged_and_an_indivisible_oversize_request_explains_the_limit()
    {
        var request = new ModelChatRequest([new("user", [new ModelText(new string('x', 500))])], new());
        RequestCompaction.Fit(request, "sample", 1000, 50, 1, 1).Should().BeSameAs(request);
        var fit = () => RequestCompaction.Fit(request, "sample", 100, 50, 1, 1);
        fit.Should().Throw<ModelProviderException>().WithMessage("*Send a shorter message or fewer files*");
    }

    [Fact]
    public void Dropped_tool_groups_keep_calls_and_results_paired_for_different_recent_windows()
    {
        for (var keep = 1; keep <= 9; keep++)
        {
            List<ModelChatMessage> messages = [new("user", [new ModelText("Goal")])];
            foreach (var id in Enumerable.Range(1, 10).Select(number => number.ToString(CultureInfo.InvariantCulture)))
            {
                messages.Add(new("assistant", [new ModelToolCall(id, "lookup", JsonSerializer.SerializeToElement(new string('x', 500)))]));
                messages.Add(new("tool", [new ModelToolResult(id, JsonSerializer.SerializeToElement(id))]));
            }

            var original = new ModelChatRequest(messages, new());
            var fit = RequestCompaction.Fit(original, "sample", 1400, 100, keep, 1);
            var contents = fit.Messages.SelectMany(message => message.Contents).ToList();
            contents.OfType<ModelToolCall>().Select(call => call.CallId).Should().Equal(contents.OfType<ModelToolResult>().Select(result => result.CallId));
            fit.Messages.TakeLast(keep).Should().Equal(messages.TakeLast(keep));
        }
    }

    [Fact]
    public void Token_estimates_include_tools_and_images_and_calibration_stays_bounded()
    {
        var request = new ModelChatRequest([new("user", [new ModelText("abc")])], new());
        TokenEstimate.Request(request).Should().Be(5);
        var image = request with { Messages = [new("user", [new ModelText("abcd"), new ModelData(new byte[1], "image/png")])] };
        TokenEstimate.Request(image).Should().Be(1606);
        var tools = image with { Options = new ModelChatOptions { Tools = [new ModelTool("lookup", "description", JsonSerializer.SerializeToElement(new { }))] } };
        TokenEstimate.Request(tools).Should().BeGreaterThan(TokenEstimate.Request(image));
        TokenEstimate.Calibration(1, 100).Should().Be(0.5);
        TokenEstimate.Calibration(100, 1).Should().Be(2);
    }

    [Fact]
    public void Compaction_returns_the_exact_estimate_without_rescanning_the_compacted_request()
    {
        var request = new ModelChatRequest([
            new("system", [new ModelText("Follow the rules.")]),
            new("user", [new ModelText("Original task")]),
            new("assistant", [
                new ModelReasoning(new string('r', 2_000), ProtectedData: "protected"),
                new ModelToolCall("one", "lookup", JsonSerializer.SerializeToElement(new string('a', 500))),
            ]),
            new("tool", [new ModelToolResult("one", JsonSerializer.SerializeToElement(new string('x', 4_000)))]),
            new("user", [new ModelText("Continue")]),
        ], new ModelChatOptions
        {
            Instructions = "Answer briefly.",
            ResponseSchema = JsonSerializer.SerializeToElement(new { type = "object" }),
            Tools = [new ModelTool("lookup", "Find", JsonSerializer.SerializeToElement(new { type = "string" }))],
        });
        var rawEstimate = TokenEstimate.Request(request);

        var (compacted, compactedEstimate) = RequestCompaction.FitAndEstimate(
            request,
            "sample",
            700,
            50,
            1,
            1,
            rawEstimate);

        compacted.Should().NotBeSameAs(request);
        compactedEstimate.Should().Be(TokenEstimate.Request(compacted));
        rawEstimate.Should().Be(TokenEstimate.Request(request));
    }

    #endregion
}
