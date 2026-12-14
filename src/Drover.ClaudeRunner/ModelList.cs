namespace Drover.ClaudeRunner;

/// <summary>
/// The models a profile's plan offers, as the tool itself reports them. The tool is started as for a turn, with no
/// tools, no settings files and no session, and is sent only the opening request its own software kits send, whose
/// answer lists the models. No message is sent, so nothing is asked of the model and nothing counts against the plan.
/// </summary>
public static class ModelList
{
    #region Private Fields

    /// <summary>The id the opening request is sent with, to find its answer among the tool's other lines.</summary>
    public const string RequestId = "drover-models";

    /// <summary>The tool's name for its account default, which is one of the other models and not a model of its own.</summary>
    private const string DefaultName = "default";

    /// <summary>How long one line of the tool's answer may be. The opening answer also lists the tool's commands.</summary>
    private const int MostLineChars = 1024 * 1024;

    private const long MostChars = 4 * 1024 * 1024;

    /// <summary>The most models one answer is read for; a plan offers a few dozen at most.</summary>
    private const int MostModels = 200;

    #endregion

    #region Properties

    /// <summary>The arguments the tool is started with to list models: a turn's, with nothing for it to run.</summary>
    public static IReadOnlyList<string> Arguments { get; } =
    [
        "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",
        "--tools", string.Empty,
        "--strict-mcp-config",
        "--setting-sources", string.Empty,
        "--no-session-persistence",
        "--max-turns", "1",
        "--disable-slash-commands",
    ];

    /// <summary>The one line written to the tool's standard input: the opening request.</summary>
    public static string Request { get; } = new JsonObject
    {
        ["type"] = "control_request",
        ["request_id"] = RequestId,
        ["request"] = new JsonObject { ["subtype"] = "initialize" },
    }.ToJsonString();

    #endregion

    #region Public Methods

    /// <summary>
    /// Starts the tool for <paramref name="profileId"/>, sends the opening request and reads the models from its
    /// answer. Null when the tool ends or stops answering before it gives one, or gives an answer with no models.
    /// </summary>
    public static async Task<JsonArray?> Read(ClaudeCli cli, string profileId, string workRoot, TimeSpan timeout, CancellationToken cancellation)
    {
        using var work = WorkFolder.Create(workRoot);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        limit.CancelAfter(timeout);
        await using var process = cli.Start(profileId, Arguments, work.Path);
        await process.Input.WriteLineAsync(Request.AsMemory(), limit.Token);
        await process.Input.FlushAsync(limit.Token);
        var lines = new BoundedLines(process.Output, MostLineChars, MostChars);

        while (await lines.Next(limit.Token) is { } line)
        {
            if (Answer(JsonLines.Read(line)) is { } answer)
            {
                // Closing the input ends the tool before it is sent anything to answer; disposing it ends what is left.
                process.Input.Close();
                return From(answer);
            }
        }

        return null;
    }

    /// <summary>
    /// The models in the tool's answer to the opening request, each with its id, the tool's name for it and the full
    /// name an alias stands for. An entry that is not a model name the runner accepts, and the account default, are
    /// left out. Null when the answer lists none.
    /// </summary>
    public static JsonArray? From(JsonObject answer)
    {
        if (answer["models"] is not JsonArray listed)
        {
            return null;
        }

        var models = new JsonArray();
        var seen = new HashSet<string>(StringComparer.Ordinal);

        foreach (var entry in listed.OfType<JsonObject>().Take(MostModels))
        {
            if (Text(entry["value"]) is not { } id || id == DefaultName || !TurnRequest.IsModelName(id) || !seen.Add(id))
            {
                continue;
            }

            var resolved = Text(entry["resolvedModel"]);
            models.Add(new JsonObject
            {
                ["id"] = id,
                ["name"] = Text(entry["displayName"]) is { Length: > 0 and <= 100 } name ? name : id,
                ["resolved"] = TurnRequest.IsModelName(resolved) ? resolved : id,
            });
        }

        return models.Count > 0 ? models : null;
    }

    #endregion

    #region Private Methods

    /// <summary>The body of the tool's answer to the runner's opening request, or null for any other line.</summary>
    private static JsonObject? Answer(JsonNode? line) =>
        line is JsonObject { } message
        && Text(message["type"]) == "control_response"
        && message["response"] is JsonObject response
        && Text(response["request_id"]) == RequestId
        && Text(response["subtype"]) == "success"
            ? response["response"] as JsonObject
            : null;

    private static string? Text(JsonNode? node) => node?.GetValueKind() == JsonValueKind.String ? node.GetValue<string>() : null;

    #endregion
}
