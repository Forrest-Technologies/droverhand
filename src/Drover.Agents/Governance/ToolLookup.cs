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
            "query": { "type": "string", "minLength": 1, "maxLength": 200, "description": "What you need to do, in a few words, or a tool's name." },
            "group": { "type": "string", "description": "One of the groups named above. Alone, it lists every tool in the group; with a query, it searches only that group." },
            "limit": { "type": "integer", "minimum": 1, "maximum": 10, "description": "How many tools a search returns. Default 5." }
          }
        }
        """);

    private static readonly JsonElement useSchema = JsonElement.Parse("""
        {
          "type": "object",
          "properties": {
            "name": { "type": "string", "description": "A tool's name, as tools_find returns it or as its group lists it." },
            "arguments": { "type": "object", "description": "The tool's arguments, as its input_schema says." }
          },
          "required": ["name", "arguments"]
        }
        """);

    private readonly Dictionary<string, AIFunction> tools;

    private readonly ToolIndex index;

    private readonly HashSet<string> listed;

    private readonly int findLimit;

    #endregion

    #region Constants

    public const string FindName = LookupTools.FindName;

    public const string UseName = LookupTools.UseName;

    /// <summary>What a tool event says about a call the model made through <c>tools_use</c>.</summary>
    public const string Via = "tools.use";

    private const int SuggestionCount = 3;

    private const int MaxQueryLength = 200;

    private const int MaxDescriptionLength = 400;

    private const int DefaultFindCount = 5;

    // Only the best matches carry their schema: one tool's schema can be thousands of characters, and every result
    // stays in the run's context. The rest are named and described; tools_use answers a wrong call with the schema.
    private const int SchemaHits = 2;

    private const int MaxGroupListing = 200;

    private const int MaxGroupDescriptionLength = 160;

    private const int MaxFindDescriptionLength = 2_000;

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
        index = new ToolIndex(this.tools.Values);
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

        var (given, arguments) = Read(call.Arguments);
        var name = Canonical(given);
        return Problem(given, arguments) is null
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

    /// <summary>
    /// The full name a <c>tools_use</c> call means: the name itself, or a tool's short name as its group lists it
    /// (without the connection's prefix) when only one tool has it. Null when it names no unlisted tool.
    /// </summary>
    private string? Canonical(string? given)
    {
        if (string.IsNullOrWhiteSpace(given))
        {
            return null;
        }

        var name = given.Trim();

        if (tools.ContainsKey(name))
        {
            return name;
        }

        var matches = ShortMatches(name);
        return matches.Count == 1 ? matches[0] : null;
    }

    private List<string> ShortMatches(string name) =>
        [.. tools.Keys.Where(full => string.Equals(ToolIndex.ShortName(full), name, StringComparison.OrdinalIgnoreCase)
            || string.Equals(full, name, StringComparison.OrdinalIgnoreCase)).Order(StringComparer.Ordinal)];

    /// <summary>What is wrong with a <c>tools_use</c> call, in words for the model, or null when it can be made.</summary>
    private string? Problem(string? given, JsonElement? arguments)
    {
        if (string.IsNullOrWhiteSpace(given))
        {
            return "Pass the name of a tool from tools_find or from a group.";
        }

        if (listed.Contains(given.Trim()))
        {
            return $"Call {given.Trim()} directly.";
        }

        if (Canonical(given) is not { } name)
        {
            var ambiguous = ShortMatches(given.Trim());
            return ambiguous.Count > 1
                ? $"More than one tool is named {given.Trim()}: {string.Join(", ", ambiguous)}. Pass the full name."
                : $"No tool is named {given.Trim()}.{Suggest(given)} Search with tools_find, then use a name it returns.";
        }

        if (arguments is not { } values)
        {
            return $"Pass the arguments for {name} as an object, as its input_schema says.";
        }

        return ToolArgumentSchema.Problem(tools[name].JsonSchema, values) is { } problem ? $"{name}: {problem}" : null;
    }

    /// <summary>The closest names to one that matched none, so the model can try again without a search.</summary>
    private string Suggest(string given)
    {
        var close = index.Search(given.Replace("__", " ", StringComparison.Ordinal), null, SuggestionCount);
        return close.Count == 0 ? "" : $" The closest are {string.Join(", ", close.Select(tool => tool.Name))}.";
    }

    /// <summary>
    /// A refused <c>tools_use</c> call. When it named a real tool, the refusal carries that tool's input_schema, so the
    /// model can fix its arguments and call again at once, without a search.
    /// </summary>
    private ToolOutcome Refuse(string? given, JsonElement? arguments)
    {
        var problem = Problem(given, arguments) ?? "The call could not be made. Try it again.";
        return Canonical(given) is { } name
            ? new ToolOutcome(MessageParts.ToJson(new { error = problem, name, input_schema = tools[name].JsonSchema }), true)
            : Refusal(problem);
    }

    /// <summary>The best matches for a query, each with what the model needs to call it.</summary>
    private JsonElement Find(string query, string? group, int count) =>
        MessageParts.ToJson(index.Search(query, group, count).Select((tool, rank) => new
        {
            name = tool.Name,
            group = ToolIndex.GroupOf(tool),
            description = Cut(tool.Description, MaxDescriptionLength),
            input_schema = rank < SchemaHits ? tool.JsonSchema : (JsonElement?)null,
            asks = tool.GetService<ApprovalRequiredAIFunction>() is not null,
        }).ToList());

    /// <summary>
    /// Every tool of one group, by name and a short description and without schemas, so a large group stays small. The
    /// model searches by a name to get that tool's schema.
    /// </summary>
    private JsonElement Browse(string group)
    {
        var all = index.InGroup(group);
        return MessageParts.ToJson(new
        {
            group,
            count = all.Count,
            tools = all.Take(MaxGroupListing).Select(tool => new
            {
                name = tool.Name,
                description = Cut(tool.Description, MaxGroupDescriptionLength),
                asks = tool.GetService<ApprovalRequiredAIFunction>() is not null,
            }),
            next = "Search with a tool's name as the query to get its input_schema, then call it with tools_use.",
        });
    }

    /// <summary>
    /// What tools_find tells the model up front: how many tools it can reach and the groups they are in, each with a
    /// few of its tool names. It holds while the run's tools do, so a provider's prompt cache holds too.
    /// </summary>
    private string Describe()
    {
        var groups = string.Join("; ", index.Groups.Select(group =>
            $"{group.Name} ({group.Count}: {string.Join(", ", group.Sample)}{(group.Count > group.Sample.Count ? ", ..." : "")})"));
        return Cut(
            $"You have {tools.Count} more tools that are not listed here, in these groups: {groups}. Search them by what you need to do, or pass a group to see all of its tools. A search returns the input_schema of its best two matches; search by a tool's name to get that tool's. Call a tool with tools_use, by a name a search returned or a group lists.",
            MaxFindDescriptionLength);
    }

    private static string Cut(string text, int length) =>
        text.Length <= length ? text : string.Concat(text.AsSpan(0, length - 1), "…");

    private static ToolOutcome Refusal(string message) => ToolCallLedger.Error(message);

    #endregion

    #region Meta Tools

    /// <summary>
    /// A tool outside the catalog that the gate lets through: <c>tools_find</c> and <c>tools_use</c>, which read only
    /// this run's own granted tools and call nothing, and <see cref="ToolResultReader"/>, which reads only what this
    /// run's own tools already returned.
    /// </summary>
    public abstract class MetaFunction : AIFunction;

    private sealed class Finder(ToolLookup lookup) : MetaFunction
    {
        #region Private Fields

        private readonly string description = lookup.Describe();

        #endregion

        #region Overrides

        public override string Name => FindName;

        public override string Description => description;

        public override JsonElement JsonSchema => findSchema;

        protected override ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken) =>
            ValueTask.FromResult<object?>(Answer(arguments));

        #endregion

        #region Private Methods

        private ToolOutcome Answer(AIFunctionArguments arguments)
        {
            var query = arguments.TryGetValue("query", out var rawQuery) ? Text(rawQuery)?.Trim() : null;
            var groupName = arguments.TryGetValue("group", out var rawGroup) ? Text(rawGroup)?.Trim() : null;

            if (string.IsNullOrEmpty(query) && string.IsNullOrEmpty(groupName))
            {
                return Refusal("Pass a query, a group, or both.");
            }

            if (query?.Length > MaxQueryLength)
            {
                return Refusal($"Pass a query of 1 to {MaxQueryLength} characters.");
            }

            string? group = null;

            if (!string.IsNullOrEmpty(groupName) && (group = lookup.index.FindGroup(groupName)) is null)
            {
                return Refusal($"There is no group {groupName}. The groups are: {string.Join(", ", lookup.index.Groups.Select(found => found.Name))}.");
            }

            if (string.IsNullOrEmpty(query))
            {
                return new ToolOutcome(lookup.Browse(group!));
            }

            var count = arguments.TryGetValue("limit", out var rawLimit) && MessageParts.ToJson(rawLimit) is { ValueKind: JsonValueKind.Number } limit
                && limit.TryGetInt32(out var asked)
                ? Math.Clamp(asked, 1, lookup.findLimit)
                : Math.Min(DefaultFindCount, lookup.findLimit);
            return new ToolOutcome(lookup.Find(query, group, count));
        }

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
            "Runs a tool that is not listed here. Pass its name, as tools_find returns it or as its group lists it, and its arguments as its input_schema says. When you already know the arguments, call it without searching first: a wrong argument returns the tool's input_schema.";

        public override JsonElement JsonSchema => useSchema;

        protected override ValueTask<object?> InvokeCoreAsync(AIFunctionArguments arguments, CancellationToken cancellationToken)
        {
            var (name, toolArguments) = Read(arguments);
            return ValueTask.FromResult<object?>(lookup.Refuse(name, toolArguments));
        }

        #endregion
    }

    #endregion
}
