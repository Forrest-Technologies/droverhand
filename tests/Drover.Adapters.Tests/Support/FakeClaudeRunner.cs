namespace Drover.Adapters.Tests.Support;

/// <summary>
/// A stand-in for the Claude runner (src/Drover.ClaudeRunner) on its HTTP surface: sign-ins that take
/// <see cref="AcceptedCode"/>, profiles, and turns that answer with the lines a script gives. The turn lines are the
/// shapes the provider's command line tool prints in stream-json mode with partial messages (the provider's own
/// Messages stream events, wrapped as <c>stream_event</c>), as the tool's version 2.1.330 printed them.
/// </summary>
public sealed class FakeClaudeRunner(string secret, Func<JsonObject, int, IReadOnlyList<string>>? turn = null) : HttpMessageHandler
{
    #region Private Fields

    public const string AcceptedCode = "accepted-code#accepted-state";

    public const string RefusedCode = "refused-code#refused-state";

    private readonly ConcurrentQueue<ClientSignInRequest> received = [];

    private readonly ConcurrentQueue<WireRequest> turns = [];

    private readonly ConcurrentDictionary<string, bool> profiles = [];

    private readonly ConcurrentDictionary<string, bool> pending = [];

    private int turnCount;

    private int modelListings;

    #endregion

    #region Properties

    public string Secret { get; } = secret;

    public Func<JsonObject, int, IReadOnlyList<string>> Turn { get; set; } = turn ?? ((_, _) => Reply("Hello there."));

    /// <summary>The status a turn answers with instead of its lines, when set.</summary>
    public HttpStatusCode? TurnStatus { get; set; }

    /// <summary>When set, starting a sign-in answers 503 with this state (installing, install_failed or busy).</summary>
    public string? SignInState { get; set; }

    /// <summary>The models the runner lists for a profile, as it answers them.</summary>
    public JsonArray Models { get; set; } = (JsonArray)JsonNode.Parse("""
        [
          {"id":"sonnet","name":"Sonnet 5.5","resolved":"claude-sonnet-5-5"},
          {"id":"opus","name":"Opus 5.5","resolved":"claude-opus-5-5"},
          {"id":"haiku","name":"Haiku 5.5","resolved":"claude-haiku-5-5"},
          {"id":"claude-fable-5-2","name":"Fable 5.2","resolved":"claude-fable-5-2"},
          {"id":"claude-opus-4-8","name":"Opus 4.8","resolved":"claude-opus-4-8"}
        ]
        """)!;

    /// <summary>The status listing models answers with instead of <see cref="Models"/>, when set.</summary>
    public HttpStatusCode? ModelsStatus { get; set; }

    /// <summary>How many times the models were asked for.</summary>
    public int ModelListings => modelListings;

    /// <summary>When true, removing a profile fails as a runner that cannot be reached right now.</summary>
    public bool RemovalFails { get; set; }

    public IReadOnlyList<ClientSignInRequest> Received => [.. received];

    /// <summary>Every turn asked for, as the runner received it.</summary>
    public IReadOnlyList<WireRequest> Turns => [.. turns];

    #endregion

    #region Public Methods

    /// <summary>Makes a profile that is signed in, as a finished sign-in leaves it.</summary>
    public string SignedInProfile()
    {
        var profile = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        profiles[profile] = true;
        return profile;
    }

    /// <summary>The settings that point at this runner.</summary>
    public ClaudeRunnerOptions Options(params string[] models) => new()
    {
        Address = new Uri("http://claude-runner.test:8080"),
        Secret = Secret,
        Models = [.. models],
    };

    public static IReadOnlyList<string> Reply(params string[] parts)
    {
        List<string> lines = [Start(), Event(new { type = "content_block_start", index = 0, content_block = new { type = "text", text = "" } })];
        lines.AddRange(parts.Select(part => Event(new { type = "content_block_delta", index = 0, delta = new { type = "text_delta", text = part } })));
        lines.Add(Event(new { type = "content_block_stop", index = 0 }));
        lines.Add(Event(new { type = "message_delta", delta = new { stop_reason = "end_turn" }, usage = new { output_tokens = 9 } }));
        lines.Add(Event(new { type = "message_stop" }));
        lines.Add(Result());
        return lines;
    }

    public static IReadOnlyList<string> ToolUse(string id, string name, params string[] argumentParts)
    {
        List<string> lines =
        [
            Start(),
            Event(new { type = "content_block_start", index = 0, content_block = new { type = "tool_use", id, name, input = new { } } }),
        ];
        lines.AddRange(argumentParts.Select(part => Event(new { type = "content_block_delta", index = 0, delta = new { type = "input_json_delta", partial_json = part } })));
        lines.Add(Event(new { type = "content_block_stop", index = 0 }));
        lines.Add(Event(new { type = "message_delta", delta = new { stop_reason = "tool_use" }, usage = new { output_tokens = 9 } }));
        lines.Add(Event(new { type = "message_stop" }));

        // The tool refuses the call itself and goes on; a reader stops before this.
        lines.Add(Line(new { type = "system", subtype = "permission_denied" }));
        lines.Add(Result());
        return lines;
    }

    public static string Start() => Event(new
    {
        type = "message_start",
        message = new { id = "msg_fake", type = "message", role = "assistant", model = "claude-fake", usage = new { input_tokens = 8, cache_read_input_tokens = 4, cache_creation_input_tokens = 0, output_tokens = 1 } },
    });

    public static string Event(object streamed) => Line(new { type = "stream_event", @event = streamed });

    public static string RateLimit(string status, long resetsAt) =>
        Line(new { type = "rate_limit_event", rate_limit_info = new { status, resetsAt, rateLimitType = "five_hour" } });

    public static string Failed(string error, string? apiError = null, string text = "The request failed.") =>
        Line(new
        {
            type = "assistant",
            error,
            api_error = apiError,
            is_api_error_message = true,
            message = new { role = "assistant", model = "<synthetic>", content = new[] { new { type = "text", text } } },
        });

    public static string Result(bool isError = false) => Line(new { type = "result", subtype = "success", is_error = isError });

    #endregion

    #region Interface Implementations

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        if (request.Headers.Authorization is not { Scheme: "Bearer" } authorization || authorization.Parameter != Secret)
        {
            return new HttpResponseMessage(HttpStatusCode.Unauthorized);
        }

        var body = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellationToken);
        var path = request.RequestUri!.AbsolutePath.Split('/', StringSplitOptions.RemoveEmptyEntries);

        return (request.Method.Method, path) switch
        {
            ("POST", ["v1", "sign-ins"]) => Begin(),
            ("POST", ["v1", "sign-ins", var profile, "code"]) => Finish(profile, JsonNode.Parse(body)!["code"]!.GetValue<string>()),
            ("GET", ["v1", "profiles", var profile]) => profiles.TryGetValue(profile, out var signedIn) ? Json(new { signedIn }) : new HttpResponseMessage(HttpStatusCode.NotFound),
            ("DELETE", ["v1", "profiles", var profile]) => Remove(profile),
            ("POST", ["v1", "profiles", var profile, "turns"]) => RunTurn(request, profile, body),
            ("GET", ["v1", "profiles", var profile, "models"]) => ListModels(profile),
            _ => new HttpResponseMessage(HttpStatusCode.NotFound),
        };
    }

    #endregion

    #region Private Methods

    private HttpResponseMessage Begin()
    {
        if (SignInState is { } state)
        {
            return Json(new { error = "Not now.", state }, HttpStatusCode.ServiceUnavailable);
        }

        var profile = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        received.Enqueue(new ClientSignInRequest(ClientSignInActions.Start, profile, null));
        pending[profile] = true;
        profiles[profile] = false;
        return Json(new { profile, address = $"https://claude.ai/oauth/authorize?{Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(8))}" });
    }

    private HttpResponseMessage Finish(string profile, string code)
    {
        received.Enqueue(new ClientSignInRequest(ClientSignInActions.Code, profile, code));

        if (!pending.TryRemove(profile, out _))
        {
            return new HttpResponseMessage(HttpStatusCode.NotFound);
        }

        if (code != AcceptedCode)
        {
            profiles.TryRemove(profile, out _);
            return Json(new { error = "The code was not accepted." }, HttpStatusCode.UnprocessableEntity);
        }

        profiles[profile] = true;
        return Json(new { signedIn = true });
    }

    private HttpResponseMessage Remove(string profile)
    {
        received.Enqueue(new ClientSignInRequest(ClientSignInActions.Remove, profile, null));

        if (RemovalFails)
        {
            return new HttpResponseMessage(HttpStatusCode.BadGateway);
        }

        return profiles.TryRemove(profile, out _) ? new HttpResponseMessage(HttpStatusCode.NoContent) : new HttpResponseMessage(HttpStatusCode.NotFound);
    }

    private HttpResponseMessage ListModels(string profile)
    {
        Interlocked.Increment(ref modelListings);

        if (ModelsStatus is { } status)
        {
            return new HttpResponseMessage(status);
        }

        return profiles.ContainsKey(profile)
            ? new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(new JsonObject { ["models"] = Models.DeepClone() }.ToJsonString(), Encoding.UTF8, "application/json") }
            : new HttpResponseMessage(HttpStatusCode.NotFound);
    }

    private HttpResponseMessage RunTurn(HttpRequestMessage request, string profile, string body)
    {
        turns.Enqueue(new WireRequest(request.Method.Method, request.RequestUri!, body));

        if (TurnStatus is { } status)
        {
            return new HttpResponseMessage(status);
        }

        if (!profiles.ContainsKey(profile))
        {
            return new HttpResponseMessage(HttpStatusCode.NotFound);
        }

        var lines = Turn((JsonObject)JsonNode.Parse(body)!, Interlocked.Increment(ref turnCount));
        return new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent(string.Concat(lines.Select(line => $"{line}\n")), Encoding.UTF8, "application/x-ndjson"),
        };
    }

    private static HttpResponseMessage Json(object value, HttpStatusCode status = HttpStatusCode.OK) =>
        new(status) { Content = new StringContent(JsonSerializer.Serialize(value), Encoding.UTF8, "application/json") };

    private static string Line(object value) => JsonSerializer.Serialize(value);

    #endregion
}


/// <summary>
/// The runner's wire as the suite reads it: <c>POST /v1/profiles/{id}/turns</c> with the tools by name and one user
/// message. A conversation longer than one message is a JSON transcript in the message's second text block; a tool's
/// result is an entry of a turn's <c>results</c>.
/// </summary>
public sealed class ClaudeRunnerWire : IChatWire
{
    #region Properties

    public static ClaudeRunnerWire Instance { get; } = new();

    #endregion

    #region Interface Implementations

    public bool IsModelCall(WireRequest request) => request.Uri.AbsolutePath.EndsWith("/turns", StringComparison.Ordinal);

    public IReadOnlyList<string> SentToolNames(WireRequest request) =>
        [.. request.Json.GetProperty("tools").EnumerateArray().Select(tool => tool.GetProperty("name").GetString()!)];

    public string? SentToolResult(WireRequest request, string callId) =>
        Transcript(request) is { } transcript
            ? transcript.GetProperty("turns").EnumerateArray()
                .Where(turn => turn.TryGetProperty("results", out _))
                .SelectMany(turn => turn.GetProperty("results").EnumerateArray())
                .Where(result => result.GetProperty("tool_call_id").GetString() == callId)
                .Select(result => result.GetProperty("output").GetString())
                .SingleOrDefault()
            : null;

    public StructuredFormat SentStructuredFormat(WireRequest request) => new(StructuredFormatKind.None);

    public IReadOnlyList<string> SentProtectedReasoning(WireRequest request) => [];

    #endregion

    #region Public Methods

    /// <summary>The transcript a turn carried, or null for a turn of one message sent as itself.</summary>
    public static JsonElement? Transcript(WireRequest request)
    {
        var blocks = request.Json.GetProperty("content").EnumerateArray().ToList();

        return blocks is [{ } preamble, { } document, ..]
            && preamble.GetProperty("type").GetString() == "text"
            && preamble.GetProperty("text").GetString() == ClaudeCodeTurn.TranscriptPreamble
                ? JsonElement.Parse(document.GetProperty("text").GetString()!)
                : null;
    }

    #endregion
}
