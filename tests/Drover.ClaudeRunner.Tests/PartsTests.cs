namespace Drover.ClaudeRunner.Tests;

/// <summary>The runner's checks on what it is given, and the stand-in tool server the provider's tool sees.</summary>
[UnsupportedOSPlatform("windows")]
public sealed class PartsTests
{
    #region Profiles and Codes

    [Theory]
    [InlineData("0123456789abcdef0123456789abcdef", true)]
    [InlineData("0123456789ABCDEF0123456789ABCDEF", false)]
    [InlineData("0123456789abcdef0123456789abcde", false)]
    [InlineData("0123456789abcdef0123456789abcdef\n", false)]
    [InlineData("../0123456789abcdef0123456789ab", false)]
    [InlineData("", false)]
    [InlineData(null, false)]
    public void A_profile_id_is_32_lowercase_hex_characters_and_nothing_else(string? id, bool valid) =>
        Profiles.IsValidId(id).Should().Be(valid);

    [Fact]
    public void New_profile_ids_are_valid_and_differ() =>
        Enumerable.Range(0, 50).Select(_ => Profiles.NewId()).Should().OnlyHaveUniqueItems().And.OnlyContain(id => Profiles.IsValidId(id));

    [Theory]
    [InlineData("code#state", true)]
    [InlineData("code", false)]
    [InlineData("#state", false)]
    [InlineData("code#", false)]
    [InlineData("a#b#c", false)]
    [InlineData("code #state", false)]
    [InlineData("code#state\nmore", false)]
    [InlineData("", false)]
    [InlineData(null, false)]
    public void Only_a_whole_code_is_written_to_the_tool(string? code, bool whole) => SignIns.LooksWhole(code).Should().Be(whole);

    [Fact]
    public void A_code_longer_than_any_real_one_is_not_written_to_the_tool() =>
        SignIns.LooksWhole($"{new string('a', SignIns.LongestCode)}#b").Should().BeFalse();

    #endregion

    #region Turns

    [Theory]
    [InlineData("""{"model":"--settings","content":[{"type":"text","text":"Hi"}]}""")]
    [InlineData("""{"model":"sonnet","content":[]}""")]
    [InlineData("""{"model":"sonnet","content":[{"type":"document","source":{}}]}""")]
    [InlineData("""{"model":"sonnet","system":7,"content":[{"type":"text","text":"Hi"}]}""")]
    [InlineData("""{"model":"sonnet","tools":[{"name":"a/b","inputSchema":{}}],"content":[{"type":"text","text":"Hi"}]}""")]
    [InlineData("""{"model":"sonnet","tools":[{"name":"ok","inputSchema":"x"}],"content":[{"type":"text","text":"Hi"}]}""")]
    [InlineData("""[]""")]
    public void A_turn_the_runner_does_not_take_is_refused_with_a_reason(string body)
    {
        var (request, problem) = TurnRequest.Read(JsonNode.Parse(body));

        request.Should().BeNull();
        problem.Should().NotBeNullOrWhiteSpace();
    }

    [Fact]
    public void A_turn_with_a_model_alias_tools_and_a_picture_is_taken()
    {
        var (request, problem) = TurnRequest.Read(JsonNode.Parse(
            """{"model":"claude-sonnet-5-5[1m]","system":"s","tools":[{"name":"get_weather","description":"d","inputSchema":{"type":"object"}}],"content":[{"type":"text","text":"Hi"},{"type":"image","source":{"type":"base64","media_type":"image/png","data":"AA=="}}]}"""));

        problem.Should().BeNull();
        request!.Model.Should().Be("claude-sonnet-5-5[1m]");
        request.Tools.Should().ContainSingle();
    }

    [Theory]
    [InlineData("""{"type":"stream_event","event":{}}""", true)]
    [InlineData("""{"type":"rate_limit_event"}""", true)]
    [InlineData("""{"type":"result"}""", true)]
    [InlineData("""{"type":"assistant","error":"rate_limit"}""", true)]
    [InlineData("""{"type":"assistant","message":{}}""", false)]
    [InlineData("""{"type":"system","subtype":"init","cwd":"/tmp"}""", false)]
    [InlineData("""{"type":"user","message":{}}""", false)]
    [InlineData("not json", false)]
    public void Only_the_reply_lines_leave_the_runner(string line, bool kept) => Turns.Keep(line).Should().Be(kept);

    #endregion

    #region Turn Places

    [Fact]
    public async Task Stopping_a_place_that_was_given_back_does_nothing()
    {
        using var turns = Lanes(1, 0);
        var place = (await turns.Enter(Profile, Token)).Place!;

        place.Dispose();

        FluentActions.Invoking(place.Stop).Should().NotThrow();
        await turns.Close(Profile);
    }

    [Fact]
    public async Task Closing_a_profile_turns_away_waiting_and_later_turns_and_waits_for_the_running_one_to_leave()
    {
        using var turns = Lanes(1, 1);
        var running = (await turns.Enter(Profile, Token)).Place!;
        var waiting = turns.Enter(Profile, Token);

        var closing = turns.Close(Profile);
        var turnedAway = await waiting.WaitAsync(TimeSpan.FromSeconds(5), Token);
        await Task.Delay(TimeSpan.FromMilliseconds(200), Token);

        turnedAway.IsClosed.Should().BeTrue("a turn waiting in the queue is woken and refused");
        running.Cancel.IsCancellationRequested.Should().BeTrue("the running turn is stopped");
        closing.IsCompleted.Should().BeFalse("the folder may not go while a turn is still in it");
        (await turns.Enter(Profile, Token)).IsClosed.Should().BeTrue("no turn starts in a profile being removed");

        running.Dispose();
        await closing.WaitAsync(TimeSpan.FromSeconds(5), Token);
        (await turns.Enter(Profile, Token)).IsClosed.Should().BeTrue("nor after it is removed");
    }

    #endregion

    #region Stand-in Tool Server

    [Fact]
    public void The_stand_in_server_lists_the_turns_tools_and_runs_none_of_them()
    {
        var tools = (JsonArray)JsonNode.Parse("""[{"name":"get_weather","description":"Weather","inputSchema":{"type":"object"}}]""")!;

        var initialized = StubToolServer.Answer(tools, """{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}""")!;
        var listed = StubToolServer.Answer(tools, """{"jsonrpc":"2.0","id":2,"method":"tools/list"}""")!;
        var called = StubToolServer.Answer(tools, """{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_weather","arguments":{}}}""")!;
        var unknown = StubToolServer.Answer(tools, """{"jsonrpc":"2.0","id":4,"method":"resources/list"}""")!;
        var notice = StubToolServer.Answer(tools, """{"jsonrpc":"2.0","method":"notifications/initialized"}""");

        initialized["result"]!["serverInfo"].Should().NotBeNull();
        listed["result"]!["tools"]![0]!["name"]!.GetValue<string>().Should().Be("get_weather");
        called["result"]!["isError"]!.GetValue<bool>().Should().BeTrue();
        unknown["error"]!["code"]!.GetValue<int>().Should().Be(-32601);
        notice.Should().BeNull("a notification has no answer");
    }

    #endregion

    #region Private Methods

    private const string Profile = "0123456789abcdef0123456789abcdef";

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    /// <summary>Turn places alone: entering and closing need neither the tool nor a profile on disk.</summary>
    private static Turns Lanes(int perProfile, int queued) =>
        new(
            Options.Create(new RunnerOptions { MostTurnsPerProfile = perProfile, MostQueuedPerProfile = queued, QueueWait = TimeSpan.FromSeconds(30) }),
            null!,
            TimeProvider.System,
            Microsoft.Extensions.Logging.Abstractions.NullLogger<Turns>.Instance);

    #endregion
}
