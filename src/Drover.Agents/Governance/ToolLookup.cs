namespace Drover.Agents.Governance;

/// <summary>
/// The run's tools that are not listed for the model by name (see <see cref="ListedTools"/>), and the two tools that
/// reach them: <c>tools_find</c> searches them, and <c>tools_use</c> calls one. A call made through <c>tools_use</c>
/// becomes a call to the real tool right where the model's answer arrives (<see cref="ToolLookupChatClient"/>), so the
/// gate, the approval, the ledger row and every event see the real tool, exactly as for a direct call. It reaches only
/// tools this run was granted, so it widens nothing.
/// </summary>
public sealed class ToolLookup
{
    #region Private Fields

    private static readonly JsonElement findSchema = JsonElement.Parse("""
        {
          "type": "object",
          "properties": {
            "query": { "type": "string", "minLength": 1, "maxLength": 200, "description": "What you need to do, in a few words." },
            "limit": { "type": "integer", "minimum": 1, "maximum": 10, "description": "How many tools to return. Default 5." }
          },
          "required": ["query"]
        }
        """);

    private static readonly JsonElement useSchema = JsonElement.Parse("""
        {
          "type": "object",
          "properties": {
            "name": { "type": "string", "description": "The name of a tool that tools_find returned." },
            "arguments": { "type": "object", "description": "The tool's arguments, as its input_schema says." }
          },
          "required": ["name", "arguments"]
        }
        """);

    private readonly Dictionary<string, AIFunction> tools;

    private readonly HashSet<string> listed;

    private readonly int findLimit;

    #endregion

    #region Constants

    public const string FindName = "tools_find";

    public const string UseName = "tools_use";

    private const int MaxQueryLength = 200;

    private const int MaxDescriptionLength = 400;

    private const int DefaultFindCount = 5;

    #endregion

    #region Constructors

    /// <param name="tools">The run's governed functions that are not listed, one per tool.</param>
    /// <param name="listed">The names the model is shown directly, so a <c>tools_use</c> of one says to call it.</param>
    /// <param name="findLimit">The most tools one search returns.</param>
    public ToolLookup(IReadOnlyList<AIFunction> tools, IEnumerable<string> listed, int findLimit)
    {
        this.tools = tools.ToDictionary(tool => tool.Name, StringComparer.Ordinal);
        this.listed = [.. listed];
        this.findLimit = Math.Max(1, findLimit);
        MetaTools = [new Finder(this), new User(this)];
    }

    #endregion

    #region Properties

    /// <summary><c>tools_find</c> and <c>tools_use</c>, listed for the model in place of the tools they reach.</summary>
    public IReadOnlyList<AIFunction> MetaTools { get; }

    #endregion

    #region Public Methods

    /// <summary>Whether a tool of this name is reached through the lookup rather than listed.</summary>
    public bool Holds(string name) => tools.ContainsKey(name);

    /// <summary>
    /// The real call behind a valid <c>tools_use</c> call: the same call id, the tool's own name and its arguments.
    /// Null when the call is not a <c>tools_use</c> call or cannot be made; the <c>tools_use</c> function then says why.
    /// </summary>
    public FunctionCallContent? Resolve(FunctionCallContent call)
    {
        if (call.Name != UseName)
        {
            return null;
        }

        var (name, arguments) = Read(call.Arguments);
        return Problem(name, arguments) is null
            ? new FunctionCallContent(call.CallId, name!, ToDictionary(arguments!.Value))
            {
                AdditionalProperties = call.AdditionalProperties,
                RawRepresentation = call.RawRepresentation,
            }
            : null;
    }

    /// <summary>
    /// A call to a tool that is not listed, written back the way the model made it: as a <c>tools_use</c> call. The
    /// model is never shown a call to a tool it was not given.
    /// </summary>
    public FunctionCallContent Disguise(FunctionCallContent call) =>
        new(call.CallId, UseName, new Dictionary<string, object?>
        {
            ["name"] = call.Name,
            ["arguments"] = MessageParts.ToJson(call.Arguments ?? new Dictionary<string, object?>()),
        })
        {
            AdditionalProperties = call.AdditionalProperties,
            RawRepresentation = call.RawRepresentation,
        };

    #endregion

    #region Private Methods

    private static (string? Name, JsonElement? Arguments) Read(IDictionary<string, object?>? arguments)
    {
        if (arguments is null)
        {
            return (null, null);
        }

        var name = arguments.TryGetValue("name", out var rawName) ? Text(rawName) : null;
        var toolArguments = arguments.TryGetValue("arguments", out var rawArguments) ? Object(rawArguments) : null;
        return (name, toolArguments);
    }

    private static string? Text(object? value) => value switch
    {
        string text => text,
        JsonElement { ValueKind: JsonValueKind.String } element => element.GetString(),
        _ => null,
    };

    /// <summary>The arguments as an object. Some models send them as a JSON string, which is read the same way.</summary>
    private static JsonElement? Object(object? value)
    {
        var element = value is null ? (JsonElement?)null : MessageParts.ToJson(value);

        if (element is { ValueKind: JsonValueKind.String } text)
        {
            try
            {
                element = JsonElement.Parse(text.GetString() ?? "");
            }
#pragma warning disable DRV0005 // Text that is not JSON is not an object; the caller is told so.
            catch (JsonException)
            {
                return null;
            }
#pragma warning restore DRV0005
        }

        return element is { ValueKind: JsonValueKind.Object } found ? found : null;
    }

    private static Dictionary<string, object?> ToDictionary(JsonElement arguments) =>
        arguments.EnumerateObject().ToDictionary(property => property.Name, property => (object?)property.Value.Clone());

    /// <summary>What is wrong with a <c>tools_use</c> call, in words for the model, or null when it can be made.</summary>
    private string? Problem(string? name, JsonElement? arguments)
    {
        if (string.IsNullOrWhiteSpace(name))
        {
            return "Pass the name of a tool that tools_find returned.";
        }

        if (listed.Contains(name))
        {
            return $"Call {name} directly.";
        }

        if (!tools.TryGetValue(name, out var tool))
        {
            return $"No tool is named {name}. Search with tools_find, then use a name it returns.";
        }

        if (arguments is not { } given)
        {
            return $"Pass the arguments for {name} as an object, as its input_schema says.";
        }

        return SchemaProblem(name, tool.JsonSchema, given);
    }

    /// <summary>
    /// The first problem with the arguments against the tool's schema: a required property left out, or a property
    /// the schema does not allow. The tool server still checks everything else, as it does for a direct call.
    /// </summary>
    private static string? SchemaProblem(string name, JsonElement schema, JsonElement arguments)
    {
        if (schema.ValueKind is not JsonValueKind.Object)
        {
            return null;
        }

        if (schema.TryGetProperty("required", out var required) && required.ValueKind is JsonValueKind.Array)
        {
            foreach (var property in required.EnumerateArray())
            {
                if (property.GetString() is { } wanted && !arguments.TryGetProperty(wanted, out _))
                {
                    return $"{name} needs the argument {wanted}.";
                }
            }
        }

        var closed = schema.TryGetProperty("additionalProperties", out var additional) && additional.ValueKind is JsonValueKind.False;
        var properties = schema.TryGetProperty("properties", out var declared) && declared.ValueKind is JsonValueKind.Object ? declared : (JsonElement?)null;

        if (closed && properties is { } known)
        {
            foreach (var argument in arguments.EnumerateObject())
            {
                if (!known.TryGetProperty(argument.Name, out _))
                {
                    return $"{name} has no argument {argument.Name}.";
                }
            }
        }

        return null;
    }

    private JsonElement Find(string query, int count)
    {
        var words = Words(query);
        var found = tools.Values
            .Select(tool => (Tool: tool, Score: Score(tool, words)))
            .Where(match => match.Score > 0)
            .OrderByDescending(match => match.Score)
            .ThenBy(match => match.Tool.Name, StringComparer.Ordinal)
            .Take(count)
            .Select(match => new
            {
                name = match.Tool.Name,
                description = Cut(match.Tool.Description),
                input_schema = match.Tool.JsonSchema,
                asks = match.Tool.GetService<ApprovalRequiredAIFunction>() is not null,
            });

        return MessageParts.ToJson(found.ToList());
    }

    /// <summary>A name match counts three times a description match, so a tool named for the task comes first.</summary>
    private static int Score(AIFunction tool, IReadOnlyList<string> words)
    {
        var name = Words(tool.Name);
        var description = tool.Description.ToLowerInvariant();
        return words.Sum(word =>
            (name.Any(part => part.Contains(word, StringComparison.Ordinal)) ? 3 : 0)
            + (description.Contains(word, StringComparison.Ordinal) ? 1 : 0));
    }

    private static List<string> Words(string text) =>
        [.. new string([.. text.ToLowerInvariant().Select(static character => char.IsLetterOrDigit(character) ? character : ' ')])
            .Split(' ', StringSplitOptions.RemoveEmptyEntries).Where(word => word.Length > 1).Distinct()];

    private static string Cut(string text) =>
        text.Length <= MaxDescriptionLength ? text : string.Concat(text.AsSpan(0, MaxDescriptionLength - 1), "…");

    private static ToolOutcome Refusal(string message) => ToolCallLedger.Error(message);

    #endregion

    #region Meta Tools

    /// <summary>A lookup tool. The gate lets it through: it reads only this run's own granted tools and calls nothing.</summary>
    public abstract class MetaFunction : AIFunction;

    private sealed class Finder(ToolLookup lookup) : MetaFunction
    {
        #region Overrides

        public override string Name => FindName;

        public override string Description =>
            $"You have {Count(lookup.tools.Count)} more tools that are not listed here. Search them by what you need to do. Use a tool it returns with tools_use.";

        public override JsonElement JsonSchema => findSchema;

        protected override ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken)
        {
            var query = arguments.TryGetValue("query", out var raw) ? Text(raw)?.Trim() : null;

            if (string.IsNullOrEmpty(query) || query.Length > MaxQueryLength)
            {
                return ValueTask.FromResult<object?>(Refusal($"Pass a query of 1 to {MaxQueryLength} characters."));
            }

            var count = arguments.TryGetValue("limit", out var rawLimit) && MessageParts.ToJson(rawLimit) is { ValueKind: JsonValueKind.Number } limit
                && limit.TryGetInt32(out var asked)
                ? Math.Clamp(asked, 1, lookup.findLimit)
                : Math.Min(DefaultFindCount, lookup.findLimit);
            return ValueTask.FromResult<object?>(new ToolOutcome(lookup.Find(query, count)));
        }

        #endregion

        #region Private Methods

        /// <summary>Rounded down to ten, so the description, and a provider's prompt cache, holds while a few tools come and go.</summary>
        private static string Count(int count) => count < 10 ? "a few" : $"{count / 10 * 10}+";

        #endregion
    }

    /// <summary>
    /// Runs only when a <c>tools_use</c> call could not become a call to the real tool, and says why. A valid call
    /// never reaches it: it is the real tool's call by then.
    /// </summary>
    private sealed class User(ToolLookup lookup) : MetaFunction
    {
        #region Overrides

        public override string Name => UseName;

        public override string Description =>
            "Runs a tool that tools_find returned. Pass its name and its arguments as that tool's schema says.";

        public override JsonElement JsonSchema => useSchema;

        protected override ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken)
        {
            var (name, toolArguments) = Read(arguments);
            return ValueTask.FromResult<object?>(Refusal(lookup.Problem(name, toolArguments) ?? "The call could not be made. Try it again."));
        }

        #endregion
    }

    #endregion
}
