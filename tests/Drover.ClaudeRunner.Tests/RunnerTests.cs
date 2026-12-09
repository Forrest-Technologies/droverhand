namespace Drover.ClaudeRunner.Tests;

/// <summary>The runner end to end, in process, with a stand-in for the command line tool.</summary>
[UnsupportedOSPlatform("windows")]
public sealed class RunnerTests
{
    #region Private Fields

    private const string Turn = """{"model":"sonnet","system":"Be brief.","tools":[{"name":"get_weather","description":"Weather","inputSchema":{"type":"object"}}],"content":[{"type":"text","text":"Hi"}]}""";

    #endregion

    #region Secret

    [Fact]
    public async Task Every_route_but_the_health_check_needs_the_shared_secret()
    {
        await using var rig = new RunnerRig();
        var anonymous = rig.Client(withSecret: false);
        var wrong = rig.Client(withSecret: false);
        wrong.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", "not-the-secret");

        (await anonymous.GetAsync("/health", Token)).StatusCode.Should().Be(HttpStatusCode.OK);
        (await anonymous.PostAsync("/v1/sign-ins", null, Token)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await wrong.PostAsync("/v1/sign-ins", null, Token)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await wrong.GetAsync($"/v1/profiles/{new string('a', 32)}", Token)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        File.Exists(Path.Join(rig.Log, "calls")).Should().BeFalse("nothing was run for a request without the secret");
    }

    #endregion

    #region Sign-In

    [Fact]
    public async Task A_sign_in_gives_the_tools_address_and_a_new_private_profile()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();

        var started = await client.PostAsync("/v1/sign-ins", null, Token);
        var answer = (await started.Content.ReadFromJsonAsync<JsonObject>(Token))!;

        started.StatusCode.Should().Be(HttpStatusCode.OK);
        answer["address"]!.GetValue<string>().Should().StartWith("https://claude.ai/oauth/authorize?");
        var profile = answer["profile"]!.GetValue<string>();
        Profiles.IsValidId(profile).Should().BeTrue();
        File.GetUnixFileMode(Path.Join(rig.ProfilesPath, profile)).Should().Be(UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        rig.Read("calls").Should().Be("auth login --claudeai\n");
    }

    [Fact]
    public async Task A_good_code_signs_the_profile_in_and_is_kept_nowhere()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();

        var profile = await rig.SignedIn(client);
        var status = await client.GetFromJsonAsync<JsonObject>($"/v1/profiles/{profile}", Token);

        status!["signedIn"]!.GetValue<bool>().Should().BeTrue();
        Directory.EnumerateFiles(rig.Root, "*", SearchOption.AllDirectories)
            .Where(path => !path.StartsWith(rig.Log, StringComparison.Ordinal) && path != rig.Settings["ClaudeRunner:CliPath"])
            .Should().NotContain(path => File.ReadAllText(path).Contains(RunnerRig.GoodCode, StringComparison.Ordinal), "the code went to the tool's standard input only");
    }

    [Fact]
    public async Task A_code_the_tool_refuses_removes_the_profile_and_a_later_paste_finds_nothing()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.Begin(client);

        var refused = await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = "wrong-code#wrong-state" }, Token);
        var again = await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = RunnerRig.GoodCode }, Token);

        refused.StatusCode.Should().Be(HttpStatusCode.UnprocessableEntity);
        (await refused.Content.ReadAsStringAsync(Token)).Should().NotContain("wrong-code");
        again.StatusCode.Should().Be(HttpStatusCode.NotFound);
        Directory.Exists(Path.Join(rig.ProfilesPath, profile)).Should().BeFalse();
    }

    [Theory]
    [InlineData("")]
    [InlineData("no-separator")]
    [InlineData("two words#here")]
    [InlineData("#")]
    public async Task A_paste_that_is_not_a_whole_code_is_refused_and_the_sign_in_keeps_waiting(string pasted)
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.Begin(client);

        var refused = await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = pasted }, Token);
        var finished = await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = RunnerRig.GoodCode }, Token);

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        finished.StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task A_sign_in_nobody_finishes_is_ended_and_its_profile_removed()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:SignInTimeout"] = "00:00:01");
        var client = rig.Client();
        var profile = await rig.Begin(client);

        await Task.Delay(TimeSpan.FromSeconds(3), Token);

        Directory.Exists(Path.Join(rig.ProfilesPath, profile)).Should().BeFalse();
        (await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = RunnerRig.GoodCode }, Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Too_many_waiting_sign_ins_are_refused()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostSignIns"] = "1");
        var client = rig.Client();
        await rig.Begin(client);

        (await client.PostAsync("/v1/sign-ins", null, Token)).StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
    }

    #endregion

    #region Profiles

    [Theory]
    [InlineData("..%2F..%2Fetc")]
    [InlineData("ABCDEF0123456789ABCDEF0123456789")]
    [InlineData("0123456789abcdef0123456789abcdef0")]
    [InlineData("0123456789abcdef0123456789abcdeg")]
    public async Task A_profile_named_by_anything_but_a_runner_id_is_not_found(string profile)
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();

        (await client.GetAsync($"/v1/profiles/{profile}", Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await client.DeleteAsync($"/v1/profiles/{profile}", Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        File.Exists(Path.Join(rig.Log, "calls")).Should().BeFalse();
    }

    [Fact]
    public async Task Removing_a_profile_signs_the_tool_out_and_deletes_its_folder()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var removed = await client.DeleteAsync($"/v1/profiles/{profile}", Token);

        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        rig.Read("calls").Should().EndWith("auth logout\n");
        Directory.Exists(Path.Join(rig.ProfilesPath, profile)).Should().BeFalse();
        (await client.DeleteAsync($"/v1/profiles/{profile}", Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Turns

    [Fact]
    public async Task A_turn_runs_the_tool_with_no_tools_of_its_own_and_sends_back_only_the_reply_lines()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var response = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);
        var lines = (await response.Content.ReadAsStringAsync(Token)).Split('\n', StringSplitOptions.RemoveEmptyEntries);

        response.StatusCode.Should().Be(HttpStatusCode.OK);
        lines.Select(line => JsonNode.Parse(line)!["type"]!.GetValue<string>())
            .Should().Equal("stream_event", "stream_event", "stream_event", "assistant", "rate_limit_event", "result");
        JsonNode.Parse(lines[3])!["error"]!.GetValue<string>().Should().Be("rate_limit", "only an assistant line that failed is sent");

        var call = rig.Read("calls").Split('\n', StringSplitOptions.RemoveEmptyEntries)[^1];
        call.Should().StartWith("-p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --model sonnet --tools  --strict-mcp-config --mcp-config ");
        call.Should().Contain("--setting-sources  --system-prompt-file ").And.EndWith("--no-session-persistence --max-turns 1 --disable-slash-commands");
        JsonNode.Parse(rig.Read("message"))!.ToJsonString().Should().Be("""{"type":"user","message":{"role":"user","content":[{"type":"text","text":"Hi"}]}}""");
        (await File.ReadAllTextAsync(Path.Join(rig.Log, "work", "system.txt"), Token)).Should().Be("Be brief.");
        var server = JsonNode.Parse(await File.ReadAllTextAsync(Path.Join(rig.Log, "work", "servers.json"), Token))!["mcpServers"]![StubToolServer.ServerName]!;
        server["args"]!.AsArray().Select(part => part!.GetValue<string>()).TakeLast(2).First().Should().Be(StubToolServer.Command);
        JsonNode.Parse(await File.ReadAllTextAsync(Path.Join(rig.Log, "work", "tools.json"), Token))![0]!["name"]!.GetValue<string>().Should().Be("get_weather");
        Directory.EnumerateFileSystemEntries(rig.Settings["ClaudeRunner:WorkPath"]!).Should().BeEmpty("a turn's folder is removed when it ends");
    }

    [Fact]
    public async Task The_tool_is_given_none_of_the_runners_own_environment()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        Environment.SetEnvironmentVariable("ANTHROPIC_API_KEY", "an-inherited-key");

        try
        {
            var profile = await rig.SignedIn(client);
            await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);
        }
        finally
        {
            Environment.SetEnvironmentVariable("ANTHROPIC_API_KEY", null);
        }

        var names = rig.Read("env").Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(line => line.Split('=')[0]).ToHashSet();
        names.Should().NotContain("ANTHROPIC_API_KEY");
        rig.Read("env").Should().NotContain(rig.Secret);
        names.Should().Contain(["HOME", "CLAUDE_CONFIG_DIR", "BROWSER", "DISABLE_AUTOUPDATER"]);
    }

    [Fact]
    public async Task A_turn_that_is_not_one_the_runner_takes_is_refused_before_the_tool_runs()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);
        var before = rig.Read("calls");

        var flag = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn.Replace("\"sonnet\"", "\"--dangerously-skip-permissions\"", StringComparison.Ordinal), Encoding.UTF8, "application/json"), Token);
        var tool = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn.Replace("get_weather", "get weather", StringComparison.Ordinal), Encoding.UTF8, "application/json"), Token);

        flag.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        tool.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        rig.Read("calls").Should().Be(before);
    }

    [Fact]
    public async Task Ending_a_turn_early_stops_the_tool_and_everything_it_started()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(Token);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), cancel.Token);
        await Started(rig);
        await cancel.CancelAsync();
        await FluentActions.Awaiting(() => running).Should().ThrowAsync<OperationCanceledException>();

        await Task.Delay(TimeSpan.FromSeconds(5), Token);

        File.Exists(Path.Join(rig.Log, "finished")).Should().BeFalse("the tool was stopped");
        File.Exists(Path.Join(rig.Log, "child-finished")).Should().BeFalse("what the tool started was stopped with it");
    }

    [Fact]
    public async Task Too_many_turns_at_once_are_refused()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostTurns"] = "1");
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), Token);
        await Started(rig);
        var second = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);

        second.StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
        (await running).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    /// <summary>A turn the stand-in spends a few seconds on, starting something of its own that outlives it.</summary>
    private static StringContent Slow() =>
        new(Turn.Replace("\"Hi\"", "\"SLEEP\"", StringComparison.Ordinal), Encoding.UTF8, "application/json");

    /// <summary>Waits until the stand-in has read the turn's message.</summary>
    private static async Task Started(RunnerRig rig)
    {
        while (!File.Exists(Path.Join(rig.Log, "message")))
        {
            await Task.Delay(TimeSpan.FromMilliseconds(50), Token);
        }
    }

    #endregion
}
