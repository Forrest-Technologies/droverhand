namespace Drover.ClaudeRunner.Tests;

/// <summary>
/// The runner in process, with a stand-in for the provider's command line tool: a shell script that answers the
/// commands the runner gives as version 2.1.330 of the tool does, and records what it was given in <see cref="Log"/>.
/// The stand-in accepts the code <see cref="GoodCode"/> and no other.
/// </summary>
[UnsupportedOSPlatform("windows")]
public sealed class RunnerRig : IAsyncDisposable
{
    #region Private Fields

    public const string GoodCode = "good-code#good-state";

    private const string Script = """
        #!/bin/bash
        LOG='{log}'
        if [ "$1" = "--version" ]; then echo "2.1.332 (Claude Code)"; exit 0; fi
        printf '%s\n' "$*" >> "$LOG/calls"
        env > "$LOG/env"
        case "$1 $2" in
          "auth login")
            echo "Opening browser to sign in..."
            echo "If the browser didn't open, visit:"
            echo "https://claude.ai/oauth/authorize?fake$$"
            printf 'Paste code here if prompted > '
            read -r code
            if [ "$code" = "{code}" ]; then echo signed-in > "$CLAUDE_CONFIG_DIR/.credentials.json"; echo "Login successful."; exit 0; fi
            echo "Couldn't log in: That code wasn't accepted." >&2
            exit 1;;
          "auth status")
            if [ -f "$CLAUDE_CONFIG_DIR/.credentials.json" ]; then echo '{"loggedIn": true}'; exit 0; fi
            echo '{"loggedIn": false}'
            exit 1;;
          "auth logout")
            rm -f "$CLAUDE_CONFIG_DIR/.credentials.json"
            echo "Successfully logged out from your Anthropic account."
            exit 0;;
        esac
        read -r message
        printf '%s\n' "$message" > "$LOG/message"
        if printf '%s' "$message" | grep -q '"subtype":"initialize"'; then
          echo '{"type":"system","subtype":"hook_started"}'
          echo 'not json'
          echo '{"type":"control_response","response":{"subtype":"success","request_id":"someone-else","response":{"models":[{"value":"wrong"}]}}}'
          echo '{"type":"control_response","response":{"subtype":"success","request_id":"drover-models","response":{"commands":[],"models":[{"value":"default","resolvedModel":"claude-opus-5-5","displayName":"Default (recommended)"},{"value":"opus","resolvedModel":"claude-opus-5-5","displayName":"Opus 5.5"},{"value":"claude-fable-5-2","resolvedModel":"claude-fable-5-2","displayName":"Fable 5.2"},{"value":"not a model; rm -rf","displayName":"Bad"},{"value":"opus","displayName":"Again"},{"value":"claude-haiku-4-5-20251001","displayName":"Haiku 4.5"}]}}}'
          if read -r more; then printf '%s\n' "$more" > "$LOG/after-models"; fi
          touch "$LOG/models-ended"
          exit 0
        fi
        rm -rf "$LOG/work"
        cp -R "$PWD" "$LOG/work"
        echo '{"type":"system","subtype":"init","tools":[],"apiKeySource":"none"}'
        if grep -q SLEEP "$LOG/message"; then
          (sleep 3; touch "$LOG/child-finished") &
          sleep 3
          touch "$LOG/finished"
          exit 0
        fi
        echo '{"type":"stream_event","event":{"type":"message_start","message":{"id":"m","model":"x","usage":{"input_tokens":3,"output_tokens":1}}}}'
        echo '{"type":"stream_event","event":{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi"}}}'
        echo '{"type":"stream_event","event":{"type":"message_stop"}}'
        echo '{"type":"assistant","message":{"content":[{"type":"text","text":"Hi"}]}}'
        echo '{"type":"assistant","error":"rate_limit","message":{"content":[]}}'
        echo '{"type":"rate_limit_event","rate_limit_info":{"status":"allowed"}}'
        echo 'not json'
        echo '{"type":"result","subtype":"success"}'
        exit 0
        """;

    private readonly WebApplicationFactory<Program> factory;

    #endregion

    #region Constructors

    public RunnerRig(Action<Dictionary<string, string?>>? adjust = null)
    {
        Root = Path.Join(Path.GetTempPath(), $"claude-runner-tests-{Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(6))}");
        Log = Path.Join(Root, "log");
        Directory.CreateDirectory(Log);
        var cli = Path.Join(Root, "claude");
        StandIn = cli;
        File.WriteAllText(cli, Script.Replace("{log}", Log, StringComparison.Ordinal).Replace("{code}", GoodCode, StringComparison.Ordinal));
        File.SetUnixFileMode(cli, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);

        Settings = new Dictionary<string, string?>
        {
            ["ClaudeRunner:CliPath"] = cli,
            ["ClaudeRunner:ProfilesPath"] = Path.Join(Root, "profiles"),
            ["ClaudeRunner:WorkPath"] = Path.Join(Root, "work"),
            ["ClaudeRunner:Secret"] = Secret,
            ["ClaudeRunner:CommandTimeout"] = "00:00:10",
            ["ClaudeRunner:InstallerPath"] = Path.Join(Root, "install"),
            ["ClaudeRunner:InstallHome"] = Path.Join(Root, "home"),
        };
        adjust?.Invoke(Settings);

        factory = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
        {
            foreach (var (key, value) in Settings)
            {
                builder.UseSetting(key, value);
            }
        });
    }

    #endregion

    #region Properties

    public string Secret { get; } = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(24));

    public string Root { get; }

    /// <summary>The stand-in for the tool.</summary>
    public string StandIn { get; }

    /// <summary>Where the stand-in records its calls, its environment, the message it read and its turn's folder.</summary>
    public string Log { get; }

    public Dictionary<string, string?> Settings { get; }

    public string ProfilesPath => Settings["ClaudeRunner:ProfilesPath"]!;

    #endregion

    #region Public Methods

    public HttpClient Client(bool withSecret = true)
    {
        var client = factory.CreateClient();

        if (withSecret)
        {
            client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", Secret);
        }

        return client;
    }

    /// <summary>Starts a sign-in and returns its profile.</summary>
    public async Task<string> Begin(HttpClient client)
    {
        var started = await client.PostAsync("/v1/sign-ins", null, TestContext.Current.CancellationToken);
        started.StatusCode.Should().Be(HttpStatusCode.OK);
        var answer = (await started.Content.ReadFromJsonAsync<JsonObject>(TestContext.Current.CancellationToken))!;
        return answer["profile"]!.GetValue<string>();
    }

    /// <summary>Starts a sign-in and finishes it with the good code.</summary>
    public async Task<string> SignedIn(HttpClient client)
    {
        var profile = await Begin(client);
        var finished = await client.PostAsJsonAsync($"/v1/sign-ins/{profile}/code", new { code = GoodCode }, TestContext.Current.CancellationToken);
        finished.StatusCode.Should().Be(HttpStatusCode.OK);
        return profile;
    }

    public string Read(string name) => File.ReadAllText(Path.Join(Log, name));

    /// <summary>Writes a shell script the runner may run, such as a stand-in for the installer.</summary>
    public static void WriteScript(string path, string body)
    {
        File.WriteAllText(path, $"#!/bin/bash\n{body}\n");
        File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
    }

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync()
    {
        await factory.DisposeAsync();

        if (Directory.Exists(Root))
        {
            Directory.Delete(Root, recursive: true);
        }
    }

    #endregion
}
