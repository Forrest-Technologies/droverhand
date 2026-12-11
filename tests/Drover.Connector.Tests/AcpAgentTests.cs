namespace Drover.Connector.Tests;

/// <summary>
/// The connector's ACP client against agents the test plays over pipes: what it sends, what it lets through, how it
/// answers confirmations, and when it stops an agent.
/// </summary>
public sealed class AcpAgentTests : IAsyncDisposable
{
    #region Private Fields

    private static readonly AgentCommand coder = AgentCommand.Parse("coder --acp");

    private readonly TempFolder temp = new();

    private readonly FakeTimeProvider clock = new(DateTimeOffset.UtcNow);

    private readonly List<ScriptedAgent> started = [];

    private readonly ConcurrentQueue<(string Stream, string Text)> output = new();

    private readonly AcpAgents agents;

    #endregion

    #region Constructors

    public AcpAgentTests()
    {
        agents = new AcpAgents([coder], Start, NullLogger.Instance, clock);
    }

    #endregion

    #region Properties

    private Func<ScriptedAgent> NewAgent { get; set; } = () => new ScriptedAgent();

    private ScriptedAgent Agent => started[0];

    #endregion

    #region Public Methods

    public async ValueTask DisposeAsync()
    {
        await agents.DisposeAsync();

        foreach (var agent in started)
        {
            await agent.DisposeAsync();
        }

        temp.Dispose();
    }

    #endregion

    #region Tests

    [Fact]
    public async Task A_prompt_yields_message_and_activity_output_and_the_stop_reason()
    {
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                await agent.Update(new { sessionUpdate = "tool_call", toolCallId = "c1", title = "Edit notes.md", kind = "edit", status = "pending" });
                await agent.Update(new { sessionUpdate = "tool_call_update", toolCallId = "c1", status = "completed" });
                await agent.Message("Done. ");
                await agent.Message("I edited notes.md.");
                return "end_turn";
            },
        };

        var outcome = await Prompt();

        outcome.IsError.Should().BeFalse();
        var result = outcome.Result.Deserialize<LocalAgentResult>()!;
        result.StopReason.Should().Be("end_turn");
        result.Message.Should().Be("Done. I edited notes.md.");
        result.Agent.Should().Be("coder");
        output.Should().Equal(
            ("activity", "pending, edit: Edit notes.md\n"),
            ("activity", "completed, edit: Edit notes.md\n"),
            ("message", "Done. "),
            ("message", "I edited notes.md."));
        var prompt = Agent.Sent("session/prompt").GetProperty("params").GetProperty("prompt");
        prompt.GetArrayLength().Should().Be(1);
        prompt[0].GetProperty("type").GetString().Should().Be("text");
        prompt[0].GetProperty("text").GetString().Should().Be("Tidy the notes.");
    }

    [Fact]
    public async Task Thought_chunks_never_leave_the_machine()
    {
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                await agent.Update(new { sessionUpdate = "agent_thought_chunk", content = new { type = "text", text = "secret plan" } });
                await agent.Update(new { sessionUpdate = "plan", entries = new[] { new { content = "step", priority = "high", status = "pending" } } });
                await agent.Message("Hello.");
                return "end_turn";
            },
        };

        var outcome = await Prompt();

        output.Should().Equal(("message", "Hello."));
        outcome.Result.GetRawText().Should().NotContain("secret plan");
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(3)]
    public async Task A_permission_request_is_answered_with_the_allow_once_kind_wherever_it_is_listed(int position)
    {
        List<object> options =
        [
            Option("always", "Always allow", "allow_always"),
            Option("no", "Reject", "reject_once"),
            Option("never", "Reject always", "reject_always"),
        ];
        options.Insert(position, Option("yes-once", "Sure", "allow_once"));
        var answer = await AnswerTo([.. options]);

        Selected(answer).Should().Be("yes-once");
        output.Should().Contain(("activity", "Allowed once: Edit notes.md\n"));
    }

    [Fact]
    public async Task With_no_allow_once_option_it_answers_reject_once()
    {
        var answer = await AnswerTo(Option("always", "Allow once", "allow_always"), Option("nope", "Reject", "reject_once"));

        Selected(answer).Should().Be("nope");
        output.Should().Contain(("activity", "Refused: no one-time option\n"));
    }

    [Fact]
    public async Task Allow_always_is_never_chosen()
    {
        var answer = await AnswerTo(Option("allow_once", "allow_once", "allow_always"), Option("never", "Never", "reject_always"));

        answer.GetProperty("result").GetProperty("outcome").GetProperty("outcome").GetString().Should().Be("cancelled");
    }

    [Fact]
    public async Task Cancel_sends_session_cancel_answers_pending_permission_cancelled_and_kills_after_10_seconds()
    {
        var never = new TaskCompletionSource<string>();
        JsonElement? afterCancel = null;
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                await agent.Cancelled.Task;
                afterCancel = await agent.AskPermission(Option("once", "Once", "allow_once"));
                return await never.Task;
            },
        };
        using var cancel = new CancellationTokenSource();
        var prompting = agents.Prompt(Job(), temp.Path, Collect, cancel.Token);
        await Agent.Prompted.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        await cancel.CancelAsync();
        await Agent.Cancelled.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        await WaitFor(() => afterCancel is not null);
        await Task.Delay(100, TestContext.Current.CancellationToken);
        clock.Advance(TimeSpan.FromSeconds(9));
        await Task.Delay(100, TestContext.Current.CancellationToken);
        var earlyKill = Agent.Killed;
        clock.Advance(TimeSpan.FromSeconds(1));

        var stopping = async () => await prompting.WaitAsync(TimeSpan.FromSeconds(10));
        await stopping.Should().ThrowAsync<OperationCanceledException>();
        Agent.Sent("session/cancel").GetProperty("params").GetProperty("sessionId").GetString().Should().Be("s1");
        afterCancel!.Value.GetProperty("result").GetProperty("outcome").GetProperty("outcome").GetString().Should().Be("cancelled");
        earlyKill.Should().BeFalse();
        Agent.Killed.Should().BeTrue();
        agents.Running.Should().Be(0);
    }

    [Theory]
    [InlineData("fs/read_text_file")]
    [InlineData("fs/write_text_file")]
    [InlineData("terminal/create")]
    public async Task An_fs_or_terminal_request_gets_method_not_found(string method)
    {
        JsonElement? answer = null;
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                answer = await agent.Ask(method, new { sessionId = "s1", path = "/etc/passwd" });
                return "end_turn";
            },
        };

        var outcome = await Prompt();

        outcome.IsError.Should().BeFalse();
        answer!.Value.GetProperty("error").GetProperty("code").GetInt32().Should().Be(AcpConnection.MethodNotFound);
        answer.Value.TryGetProperty("result", out _).Should().BeFalse();
    }

    [Theory]
    [InlineData("not json\n", AcpConnection.InvalidSentence)]
    [InlineData("[1, 2]\n", AcpConnection.InvalidSentence)]
    [InlineData(null, AcpConnection.TooLongSentence)]
    public async Task An_invalid_or_oversized_line_kills_the_agent_and_fails_the_job(string? line, string sentence)
    {
        var never = new TaskCompletionSource<string>();
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                await agent.Raw(line is null ? [.. Enumerable.Repeat((byte)'a', AcpConnection.MaxLineBytes + 1)] : Encoding.UTF8.GetBytes(line));
                return await never.Task;
            },
        };

        var outcome = await Prompt();

        outcome.IsError.Should().BeTrue();
        Error(outcome).Should().Be(sentence);
        Agent.Killed.Should().BeTrue();
        agents.Running.Should().Be(0);
    }

    [Fact]
    public async Task Another_protocol_version_fails_with_its_sentence()
    {
        NewAgent = () => new ScriptedAgent { Version = 2 };

        var outcome = await Prompt();

        Error(outcome).Should().Be(AcpAgents.VersionSentence("2"));
        Agent.Killed.Should().BeTrue();
        Agent.Received.Select(Method).Should().NotContain("session/new");
    }

    [Fact]
    public async Task Auth_required_fails_with_the_sign_in_sentence()
    {
        NewAgent = () => new ScriptedAgent { NewSessionError = AcpAgents.AuthRequired };

        var outcome = await Prompt();

        Error(outcome).Should().Be("Sign in to the agent on that computer, then try again.");
        Agent.Killed.Should().BeTrue();
    }

    [Fact]
    public async Task Initialize_advertises_no_fs_or_terminal_and_no_mcp_servers()
    {
        await Prompt();

        var initialize = Agent.Sent("initialize").GetProperty("params");
        initialize.GetProperty("protocolVersion").GetInt32().Should().Be(1);
        var capabilities = initialize.GetProperty("clientCapabilities");
        capabilities.GetProperty("fs").GetProperty("readTextFile").GetBoolean().Should().BeFalse();
        capabilities.GetProperty("fs").GetProperty("writeTextFile").GetBoolean().Should().BeFalse();
        capabilities.GetProperty("terminal").GetBoolean().Should().BeFalse();
        var created = Agent.Sent("session/new").GetProperty("params");
        created.GetProperty("mcpServers").GetArrayLength().Should().Be(0);
        created.GetProperty("cwd").GetString().Should().Be(temp.Path);
    }

    [Fact]
    public async Task An_unknown_agent_name_is_refused()
    {
        var outcome = await Prompt(Job(agent: "other"));

        Error(outcome).Should().Be("This computer has no agent called other.");
        started.Should().BeEmpty();
    }

    [Fact]
    public void The_agent_command_starts_without_a_shell()
    {
        var agent = AgentCommand.Parse("""/opt/my agent/run "--flag=a b" 'it''s' $HOME;rm -rf x \"q\" """);

        agent.Name.Should().Be("my");
        agent.Program.Should().Be("/opt/my");
        agent.Arguments.Should().Equal("agent/run", "--flag=a b", "its", "$HOME;rm", "-rf", "x", "\"q\"");
        var start = LocalProcess.AgentStart(AgentCommand.Parse("\"/opt/My Agent/agent\" --acp $(whoami)"), temp.Path);
        start.FileName.Should().Be("/opt/My Agent/agent");
        start.ArgumentList.Should().Equal("--acp", "$(whoami)");
        start.UseShellExecute.Should().BeFalse();
        start.WorkingDirectory.Should().Be(temp.Path);
        start.RedirectStandardInput.Should().BeTrue();
        start.RedirectStandardOutput.Should().BeTrue();
        start.RedirectStandardError.Should().BeTrue();
    }

    [Fact]
    public async Task A_second_prompt_on_a_busy_session_is_refused()
    {
        var release = new TaskCompletionSource<string>();
        NewAgent = () => new ScriptedAgent { OnPrompt = (_, _) => release.Task };
        var first = agents.Prompt(Job(), temp.Path, Collect, CancellationToken.None);
        await Agent.Prompted.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        var second = await Prompt();

        Error(second).Should().Be(AcpAgents.BusySentence);
        release.SetResult("end_turn");
        (await first).IsError.Should().BeFalse();
        started.Should().HaveCount(1);
        (await Prompt()).IsError.Should().BeFalse();
        started.Should().HaveCount(1);
    }

    [Fact]
    public async Task An_idle_session_is_closed_after_15_minutes()
    {
        await Prompt();
        agents.Running.Should().Be(1);

        clock.Advance(TimeSpan.FromMinutes(15) - TimeSpan.FromSeconds(1));
        agents.Running.Should().Be(1);
        Agent.Killed.Should().BeFalse();
        clock.Advance(TimeSpan.FromSeconds(1));

        agents.Running.Should().Be(0);
        Agent.Killed.Should().BeTrue();
    }

    [Fact]
    public async Task Stopping_the_connector_kills_every_agent()
    {
        await Prompt(Job(conversation: "a"));
        await Prompt(Job(conversation: "b"));
        started.Should().HaveCount(2);

        await agents.DisposeAsync();

        started.Should().OnlyContain(agent => agent.Killed);
        Error(await Prompt(Job(conversation: "c"))).Should().Be(AcpAgents.StoppingSentence);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(6)]
    public async Task The_local_limit_controls_new_sessions_and_keeps_existing_ones_usable(int limit)
    {
        var options = CliArguments.Parse(["--max-agents", $"{limit}"]);
        await using var pool = new AcpAgents(
            [coder], Start, NullLogger.Instance, clock, maxProcesses: options.MaxAgents);
        var token = TestContext.Current.CancellationToken;

        for (var index = 0; index < limit; index++)
        {
            var job = Job(conversation: $"c{index}");
            (await pool.Prompt(job, temp.Path, Collect, token)).IsError.Should().BeFalse();
        }

        var extra = await pool.Prompt(Job(conversation: "extra"), temp.Path, Collect, token);
        Error(extra).Should().Contain($"limit of {limit} ");
        (await pool.Prompt(Job(conversation: "c0"), temp.Path, Collect, token)).IsError.Should().BeFalse();
        started.Should().HaveCount(limit);
    }

    [Theory]
    [InlineData("0")]
    [InlineData("-1")]
    [InlineData("1.5")]
    [InlineData("2147483648")]
    [InlineData("--allow-shared")]
    [InlineData(null)]
    public void An_invalid_process_limit_is_refused(string? value)
    {
        var parse = () => CliArguments.Parse(value is null ? ["--max-agents"] : ["--max-agents", value]);
        parse.Should().Throw<CliUsageException>().WithMessage("*--max-agents*");
    }

    [Fact]
    public void The_limit_defaults_to_four_and_can_be_set_while_pairing()
    {
        CliArguments.Parse([]).MaxAgents.Should().Be(4);
        var pairing = CliArguments.Parse(["https://drover.example", "ABCD-EFGH-JKLM", "--max-agents", "7"]);
        pairing.MaxAgents.Should().Be(7);
    }

    [Fact]
    public async Task A_fifth_agent_process_is_refused()
    {
        var release = new TaskCompletionSource<string>();
        NewAgent = () => new ScriptedAgent { OnPrompt = (_, _) => release.Task };
        List<Task<LocalJobOutcome>> running = [];

        for (var index = 0; index < AcpAgents.MaxProcesses; index++)
        {
            running.Add(agents.Prompt(Job(conversation: $"c{index}"), temp.Path, Collect, CancellationToken.None));
            await WaitFor(() => started.Count == index + 1);
            await started[index].Prompted.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        }

        var fifth = await Prompt(Job(conversation: "c4"));

        Error(fifth).Should().Be(AcpAgents.TooManySentence);
        started.Should().HaveCount(AcpAgents.MaxProcesses);
        release.SetResult("end_turn");
        await Task.WhenAll(running);
    }

    #endregion

    #region Private Methods

    private AgentChannel Start(AgentCommand agent, string folder)
    {
        agent.Should().Be(coder);
        folder.Should().Be(temp.Path);
        var scripted = NewAgent();
        started.Add(scripted);
        return scripted.Channel;
    }

    private LocalAgentJob Job(string? agent = null, string conversation = "thread-1") =>
        new("Tidy the notes.", agent, null, conversation, 60);

    private Task<LocalJobOutcome> Prompt(LocalAgentJob? job = null) =>
        agents.Prompt(job ?? Job(), temp.Path, Collect, CancellationToken.None).WaitAsync(TimeSpan.FromSeconds(10));

    private Task Collect(string stream, string text)
    {
        output.Enqueue((stream, text));
        return Task.CompletedTask;
    }

    private async Task<JsonElement> AnswerTo(params object[] options)
    {
        JsonElement? answer = null;
        NewAgent = () => new ScriptedAgent
        {
            OnPrompt = async (agent, _) =>
            {
                answer = await agent.AskPermission(options);
                return "end_turn";
            },
        };
        (await Prompt()).IsError.Should().BeFalse();
        return answer!.Value;
    }

    private static string? Method(JsonElement message) =>
        message.TryGetProperty("method", out var method) ? method.GetString() : null;

    private static object Option(string id, string name, string kind) => new { optionId = id, name, kind };

    private static string? Selected(JsonElement answer)
    {
        var outcome = answer.GetProperty("result").GetProperty("outcome");
        outcome.GetProperty("outcome").GetString().Should().Be("selected");
        return outcome.GetProperty("optionId").GetString();
    }

    private static string? Error(LocalJobOutcome outcome)
    {
        outcome.IsError.Should().BeTrue();
        return outcome.Result.GetProperty("error").GetString();
    }

    private static async Task WaitFor(Func<bool> condition)
    {
        for (var tries = 0; !condition(); tries++)
        {
            tries.Should().BeLessThan(1000, "the condition should hold within ten seconds");
            await Task.Delay(10, TestContext.Current.CancellationToken);
        }
    }

    #endregion
}
