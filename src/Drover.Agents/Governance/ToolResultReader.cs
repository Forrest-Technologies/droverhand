namespace Drover.Agents.Governance;

/// <summary>
/// <c>tool_result_read</c>: reads more of a long result this run's own tools returned, which the model was given only
/// the opening and end of (<see cref="ToolResultSpill"/>). It reads the call's <c>tool_calls</c> row, stored already
/// redacted, and only a call of this run: the run has read that result already, so reading more of it reaches nothing
/// new. A slice by offset, or the lines that contain a word. Either answer is shorter than the spill limit, so it is
/// never cut itself.
/// </summary>
public sealed class ToolResultReader(RunContext run) : ToolLookup.MetaFunction
{
    #region Private Fields

    private static readonly JsonElement schema = JsonElement.Parse(
        """
        {
          "type": "object",
          "properties": {
            "id": { "type": "string", "description": "The id the shortened result names." },
            "offset": { "type": "integer", "minimum": 0, "description": "Where to start reading, in characters. Default 0." },
            "length": { "type": "integer", "minimum": 1, "maximum": 12000, "description": "How many characters to read. Default 12000." },
            "find": { "type": "string", "minLength": 1, "maxLength": 200, "description": "Instead of a slice: the lines that contain this text, case ignored, with their line numbers." }
          },
          "required": ["id"],
          "additionalProperties": false
        }
        """);

    #endregion

    #region Constants

    public const int MaxLength = 12_000;

    public const int MaxMatches = 40;

    private const int MaxLineLength = 300;

    #endregion

    #region Overrides

    public override string Name => LookupTools.ReadResultName;

    public override string Description =>
        "Reads more of a long result one of your tools returned in this conversation turn, when you were shown only its opening and end. Pass the id the result names, and an offset to read from, or find to get the lines that contain a word.";

    public override JsonElement JsonSchema => schema;

    protected override async ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken)
    {
        var id = arguments.TryGetValue("id", out var rawId) ? Text(rawId) : null;

        if (string.IsNullOrWhiteSpace(id))
        {
            return ToolCallLedger.Error("Pass the id the shortened result names.");
        }

        var row = await run.Database.Transact(
            services => services.GetRequiredService<ToolCallRepository>().GetToolCall(ToolCallIds.For(run.Execution.RunId, id), cancellationToken),
            cancellationToken);

        if (row?.Result is not { } stored)
        {
            return ToolCallLedger.Error($"No result with id \"{id}\" is stored for this turn. A result from an earlier turn cannot be read here: call its tool again.");
        }

        var text = EarlierToolResults.Text(stored);
        var find = arguments.TryGetValue("find", out var rawFind) ? Text(rawFind) : null;

        if (!string.IsNullOrEmpty(find))
        {
            return new ToolOutcome(MessageParts.ToJson(Find(id, text, find)));
        }

        var offset = Number(arguments, "offset") is { } from ? Math.Clamp(from, 0, text.Length) : 0;
        var length = Number(arguments, "length") is { } asked ? Math.Clamp(asked, 1, MaxLength) : MaxLength;
        var end = Math.Min(text.Length, offset + length);
        return new ToolOutcome(MessageParts.ToJson(new
        {
            id,
            length = text.Length,
            offset,
            text = text[offset..end],
            next_offset = end < text.Length ? end : (int?)null,
        }));
    }

    #endregion

    #region Private Methods

    private static object Find(string id, string text, string find)
    {
        var lines = text.Split('\n');
        var matches = lines
            .Select((line, index) => (line, number: index + 1))
            .Where(pair => pair.line.Contains(find, StringComparison.OrdinalIgnoreCase))
            .ToList();
        return new
        {
            id,
            lines = lines.Length,
            found = matches.Count,
            matches = matches.Take(MaxMatches).Select(pair => new
            {
                line = pair.number,
                text = pair.line.Length <= MaxLineLength ? pair.line : string.Concat(pair.line.AsSpan(0, MaxLineLength - 1), "…"),
            }),
        };
    }

    private static int? Number(AIFunctionArguments arguments, string name) =>
        arguments.TryGetValue(name, out var raw) && MessageParts.ToJson(raw) is { ValueKind: JsonValueKind.Number } value && value.TryGetInt32(out var number)
            ? number
            : null;

    private static string? Text(object? value) => MessageParts.ToJson(value) is { ValueKind: JsonValueKind.String } text ? text.GetString() : null;

    #endregion
}
