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

    [Fact]
    public async Task Sign_ins_started_at_once_take_no_more_places_than_there_are_and_an_ended_one_gives_its_place_back()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostSignIns"] = "2");
        var client = rig.Client();

        var started = await Task.WhenAll(Enumerable.Range(0, 6).Select(_ => client.PostAsync("/v1/sign-ins", null, Token)));

        started.Count(response => response.StatusCode == HttpStatusCode.OK).Should().Be(2);
        started.Count(response => response.StatusCode == HttpStatusCode.ServiceUnavailable).Should().Be(4);
        var profile = (await started.First(response => response.IsSuccessStatusCode).Content.ReadFromJsonAsync<JsonObject>(Token))!["profile"]!.GetValue<string>();
        (await client.DeleteAsync($"/v1/profiles/{profile}", Token)).StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await client.PostAsync("/v1/sign-ins", null, Token)).StatusCode.Should().Be(HttpStatusCode.OK, "the removed sign-in gave its place back");
    }

    [Fact]
    public async Task A_tool_that_cannot_start_ends_the_sign_in_and_leaves_no_folder_behind()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostSignIns"] = "2");
        var client = rig.Client();
        await rig.Begin(client);
        var profiles = Directory.EnumerateFileSystemEntries(rig.ProfilesPath).ToList();
        var work = Directory.EnumerateFileSystemEntries(rig.Settings["ClaudeRunner:WorkPath"]!).ToList();
        File.SetUnixFileMode(rig.StandIn, UnixFileMode.UserRead | UnixFileMode.UserWrite);

        var started = await client.PostAsync("/v1/sign-ins", null, Token);

        started.StatusCode.Should().Be(HttpStatusCode.BadGateway);
        Directory.EnumerateFileSystemEntries(rig.ProfilesPath).Should().BeEquivalentTo(profiles, "only the waiting sign-in's profile is left");
        Directory.EnumerateFileSystemEntries(rig.Settings["ClaudeRunner:WorkPath"]!).Should().BeEquivalentTo(work);
        (await client.PostAsync("/v1/sign-ins", null, Token)).StatusCode.Should().Be(HttpStatusCode.BadGateway, "the failed start gave its place back");
    }

    #endregion

    #region Installing

    [Fact]
    public async Task The_first_sign_in_installs_the_tool_and_says_so_until_it_is_ready()
    {
        var installed = string.Empty;
        await using var rig = new RunnerRig(settings => installed = settings["ClaudeRunner:CliPath"] = Path.Join(Path.GetDirectoryName(settings["ClaudeRunner:ProfilesPath"]), "home", ".local", "bin", "claude"));
        var gate = Path.Join(rig.Root, "gate");
        RunnerRig.WriteScript(
            rig.Settings["ClaudeRunner:InstallerPath"]!,
            $"env > '{rig.Log}/install-env'\nmkdir -p \"$HOME/.local/bin\"\ncp '{rig.StandIn}' \"$HOME/.local/bin/claude\"\nwhile [ ! -f '{gate}' ]; do sleep 0.1; done");
        var client = rig.Client();
        File.Exists(installed).Should().BeFalse("nothing is installed before a sign-in asks");

        var first = await client.PostAsync("/v1/sign-ins", null, Token);

        first.StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
        (await first.Content.ReadFromJsonAsync<JsonObject>(Token))!["state"]!.GetValue<string>().Should().Be("installing");
        File.Exists(installed).Should().BeTrue("the tool's file is in place before the installer ends");
        (await State(client)).Should().Be("installing", "no sign-in starts while the installer runs, even with the tool's file in place");
        Directory.Exists(rig.ProfilesPath).Should().BeFalse();
        await File.WriteAllTextAsync(gate, string.Empty, Token);

        while (!(await client.GetFromJsonAsync<JsonObject>("/health", Token))!["installed"]!.GetValue<bool>())
        {
            await Task.Delay(TimeSpan.FromMilliseconds(100), Token);
        }

        await rig.Begin(client);
        var names = rig.Read("install-env").Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(line => line.Split('=')[0]).ToHashSet();
        names.Should().NotContain("CLAUDE_CONFIG_DIR");
        rig.Read("install-env").Should().NotContain(rig.Secret);
    }

    [Fact]
    public async Task A_failed_install_is_reported_and_the_next_sign_in_after_a_while_tries_again()
    {
        await using var rig = new RunnerRig(settings =>
        {
            settings["ClaudeRunner:CliPath"] = Path.Join(Path.GetDirectoryName(settings["ClaudeRunner:ProfilesPath"]), "missing");
            settings["ClaudeRunner:InstallRetryAfter"] = "00:00:02";
        });
        RunnerRig.WriteScript(rig.Settings["ClaudeRunner:InstallerPath"]!, $"echo tried >> '{rig.Log}/installs'\nexit 1");
        var client = rig.Client();

        (await State(client)).Should().Be("install_failed", "an install that fails at once is reported at once");
        (await State(client)).Should().Be("install_failed", "a failure is not tried again straight away");
        rig.Read("installs").Split('\n', StringSplitOptions.RemoveEmptyEntries).Should().HaveCount(1);

        await Task.Delay(TimeSpan.FromSeconds(2), Token);
        (await State(client)).Should().Be("install_failed");
        rig.Read("installs").Split('\n', StringSplitOptions.RemoveEmptyEntries).Should().HaveCount(2, "a later sign-in tries again");

        Directory.Exists(rig.ProfilesPath).Should().BeFalse("no sign-in started while the tool was missing");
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
        (await client.GetAsync($"/v1/profiles/{profile}/models", Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        File.Exists(Path.Join(rig.Log, "calls")).Should().BeFalse();
    }

    [Fact]
    public async Task A_profiles_models_are_the_ones_the_tool_lists_and_asking_sends_no_message()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var answer = await client.GetFromJsonAsync<JsonObject>($"/v1/profiles/{profile}/models", Token);

        answer!["models"]!.ToJsonString().Should().Be(
            """[{"id":"opus","name":"Opus 5.5","resolved":"claude-opus-5-5"},{"id":"claude-fable-5-2","name":"Fable 5.2","resolved":"claude-fable-5-2"},{"id":"claude-haiku-4-5-20251001","name":"Haiku 4.5","resolved":"claude-haiku-4-5-20251001"}]""");
        var call = rig.Read("calls").Split('\n', StringSplitOptions.RemoveEmptyEntries)[^1];
        call.Should().StartWith("-p --input-format stream-json --output-format stream-json").And.Contain("--tools  --strict-mcp-config --setting-sources  --no-session-persistence");
        call.Should().NotContain("--model").And.NotContain("--mcp-config");
        rig.Read("message").Should().Contain("\"subtype\":\"initialize\"").And.Contain("drover-models");
        File.Exists(Path.Join(rig.Log, "after-models")).Should().BeFalse("nothing is sent after the opening request");
        rig.Read("env").Should().NotContain(rig.Secret);
    }

    [Fact]
    public async Task A_tool_that_lists_no_models_is_a_bad_gateway()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);
        RunnerRig.WriteScript(rig.StandIn, "if [ \"$1\" = \"--version\" ]; then echo \"2.1.332 (Claude Code)\"; exit 0; fi\nread -r line\necho '{\"type\":\"system\"}'\nexit 0");

        var answer = await client.GetAsync($"/v1/profiles/{profile}/models", Token);

        answer.StatusCode.Should().Be(HttpStatusCode.BadGateway);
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
        var environment = rig.Read("env").Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(line => line.Split('=', 2)).ToDictionary(pair => pair[0], pair => pair[1]);
        environment["XDG_CACHE_HOME"].Should().Be(environment["TMPDIR"], "the tool's cache goes into the turn's own folder");
        environment["XDG_STATE_HOME"].Should().Be(environment["TMPDIR"]);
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

    [Fact]
    public async Task A_profiles_turn_beyond_its_places_waits_in_its_queue_and_runs_after()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostTurnsPerProfile"] = "1");
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), Token);
        await Started(rig);
        var queued = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);

        queued.StatusCode.Should().Be(HttpStatusCode.OK);
        (await queued.Content.ReadAsStringAsync(Token)).Should().Contain("message_stop");
        File.Exists(Path.Join(rig.Log, "finished")).Should().BeTrue("the queued turn ran after the first");
        (await running).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task A_profiles_turn_finds_its_queue_full_and_is_refused_at_once()
    {
        await using var rig = new RunnerRig(settings =>
        {
            settings["ClaudeRunner:MostTurnsPerProfile"] = "1";
            settings["ClaudeRunner:MostQueuedPerProfile"] = "0";
        });
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), Token);
        await Started(rig);
        var second = await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);

        second.StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
        File.Exists(Path.Join(rig.Log, "finished")).Should().BeFalse("the refusal did not wait");
        (await running).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task Removing_a_profile_stops_its_running_turns_first()
    {
        await using var rig = new RunnerRig();
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), Token);
        await Started(rig);
        var removed = await client.DeleteAsync($"/v1/profiles/{profile}", Token);
        await running;

        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        await Task.Delay(TimeSpan.FromSeconds(4), Token);
        File.Exists(Path.Join(rig.Log, "finished")).Should().BeFalse("the turn was stopped before the profile went");
        File.Exists(Path.Join(rig.Log, "child-finished")).Should().BeFalse();
        Directory.Exists(Path.Join(rig.ProfilesPath, profile)).Should().BeFalse();
    }

    [Fact]
    public async Task Removing_a_profile_turns_away_its_queued_turn()
    {
        await using var rig = new RunnerRig(settings => settings["ClaudeRunner:MostTurnsPerProfile"] = "1");
        var client = rig.Client();
        var profile = await rig.SignedIn(client);

        var running = client.PostAsync($"/v1/profiles/{profile}/turns", Slow(), Token);
        await Started(rig);
        var queued = client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token);
        await Task.Delay(TimeSpan.FromMilliseconds(300), Token);
        var removed = await client.DeleteAsync($"/v1/profiles/{profile}", Token);

        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await queued).StatusCode.Should().Be(HttpStatusCode.NotFound);
        await running;
        (await client.PostAsync($"/v1/profiles/{profile}/turns", new StringContent(Turn, Encoding.UTF8, "application/json"), Token)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        Directory.Exists(Path.Join(rig.ProfilesPath, profile)).Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    /// <summary>A turn the stand-in spends a few seconds on, starting something of its own that outlives it.</summary>
    private static StringContent Slow() =>
        new(Turn.Replace("\"Hi\"", "\"SLEEP\"", StringComparison.Ordinal), Encoding.UTF8, "application/json");

    /// <summary>Starts a sign-in and returns the state the runner names when it cannot.</summary>
    private static async Task<string?> State(HttpClient client)
    {
        var started = await client.PostAsync("/v1/sign-ins", null, Token);
        return (await started.Content.ReadFromJsonAsync<JsonObject>(Token))?["state"]?.GetValue<string>();
    }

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
