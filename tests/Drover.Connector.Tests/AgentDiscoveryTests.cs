namespace Drover.Connector.Tests;

/// <summary>
/// Finding agent programs already on the computer from the bundled registry, and picking a conversation up again
/// after the connector restarts.
/// </summary>
public sealed class AgentDiscoveryTests : IAsyncDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    private readonly List<ScriptedAgent> started = [];

    #endregion

    #region Public Methods

    public async ValueTask DisposeAsync()
    {
        foreach (var agent in started)
        {
            await agent.DisposeAsync();
        }

        temp.Dispose();
    }

    #endregion

    #region Tests

    [Fact]
    public void Lists_agents_whose_command_is_on_path_from_the_bundled_registry()
    {
        var bin = temp.Folder("bin");
        var other = temp.Folder("other");
        var goose = AgentRegistry.Bundled.Single(agent => agent.Id == "goose");
        var program = Path.Combine(bin, OperatingSystem.IsWindows() ? $"{goose.Command}.exe" : goose.Command);
        File.WriteAllText(program, string.Empty);
        File.WriteAllText(Path.Combine(other, "not-an-agent"), string.Empty);

        var found = AgentRegistry.Installed(string.Join(Path.PathSeparator, other, bin, Path.Combine(temp.Path, "missing")));

        found.Should().ContainSingle().Which.Should().BeEquivalentTo(new AgentCommand("goose", program, goose.Arguments));
        AgentRegistry.Installed(other).Should().BeEmpty("an agent is offered only when its program is on this computer");
    }

    [Fact]
    public void The_bundled_registry_names_each_program_once_and_never_a_package_runner()
    {
        AgentRegistry.Bundled.Should().NotBeEmpty();
        AgentRegistry.Bundled.Select(agent => agent.Command).Should().OnlyHaveUniqueItems()
            .And.NotContain(["npx", "uvx", "node", "python", "sh", "bash", "cmd", "powershell"])
            .And.OnlyContain(command => command.Length > 0 && !command.Contains('/') && !command.Contains('\\') && !command.Contains(' '));
        AgentRegistry.Bundled.Select(agent => agent.Id).Should().OnlyHaveUniqueItems();
    }

    [Fact]
    public void An_agent_the_person_named_wins_over_an_installed_one_of_the_same_name()
    {
        var bin = temp.Folder("bin");
        File.WriteAllText(Path.Combine(bin, OperatingSystem.IsWindows() ? "goose.exe" : "goose"), string.Empty);
        var named = AgentCommand.Parse("goose --mine");

        AgentRegistry.WithInstalled([named], bin).Should().ContainSingle().Which.Should().BeSameAs(named);
    }

    [Fact]
    public async Task A_restart_calls_session_load_when_advertised_and_starts_new_when_not()
    {
        var file = Path.Combine(temp.Folder("config"), "agent-sessions.json");

        var loads = await AfterRestart(file, "loader", loadSession: true, known: ["first"]);
        Methods(loads).Should().Contain("session/load").And.NotContain("session/new");
        loads.Sent("session/load").GetProperty("params").GetProperty("sessionId").GetString().Should().Be("first");
        loads.Sent("session/prompt").GetProperty("params").GetProperty("sessionId").GetString().Should().Be("first");

        var plain = await AfterRestart(file, "plain", loadSession: false, known: ["first"]);
        Methods(plain).Should().Contain("session/new").And.NotContain("session/load");

        var forgot = await AfterRestart(file, "forgetful", loadSession: true, known: []);
        Methods(forgot).Should().ContainInOrder("session/load", "session/new");
        forgot.Sent("session/prompt").GetProperty("params").GetProperty("sessionId").GetString().Should().Be("second");
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// One prompt through a first connector, then the same prompt through a second one that shares only the file:
    /// returns the agent the second one started.
    /// </summary>
    private async Task<ScriptedAgent> AfterRestart(string file, string name, bool loadSession, IReadOnlyList<string> known)
    {
        var agent = AgentCommand.Parse($"{name} --acp");
        var job = new LocalAgentJob("Tidy the notes.", null, null, "thread-1", 60);
        var output = new ConcurrentQueue<string>();

        await using (var before = new AcpAgents([agent], (_, _) => Start(new ScriptedAgent { LoadSession = loadSession, SessionId = "first" }), NullLogger.Instance, sessionsFile: file))
        {
            (await before.Prompt(job, temp.Path, Ignore, TestContext.Current.CancellationToken)).IsError.Should().BeFalse();
        }

        ScriptedAgent? second = null;
        await using var after = new AcpAgents(
            [agent],
            (_, _) => Start(second = new ScriptedAgent { LoadSession = loadSession, Known = known, SessionId = "second" }),
            NullLogger.Instance,
            sessionsFile: file);
        var outcome = await after.Prompt(
            job,
            temp.Path,
            (_, text) =>
            {
                output.Enqueue(text);
                return Task.CompletedTask;
            },
            TestContext.Current.CancellationToken);

        outcome.IsError.Should().BeFalse();
        output.Should().NotContain(text => text.Contains("replayed", StringComparison.Ordinal), "what a load replays never reaches the bot");
        return second!;
    }

    private AgentChannel Start(ScriptedAgent agent)
    {
        started.Add(agent);
        return agent.Channel;
    }

    private static Task Ignore(string stream, string text) => Task.CompletedTask;

    private static IEnumerable<string?> Methods(ScriptedAgent agent) =>
        agent.Received.Select(message => message.TryGetProperty("method", out var method) ? method.GetString() : null);

    #endregion
}
