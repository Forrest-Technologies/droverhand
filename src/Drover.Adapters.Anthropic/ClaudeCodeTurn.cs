namespace Drover.Adapters.Anthropic;

/// <summary>
/// One call, as the runner takes it: the model, the bot's instructions, the tools the model may ask for, and one user
/// message. The tool takes the person's side of a conversation only, so the conversation is always sent as a
/// transcript: a short preamble, then a JSON document of the turns (what was written, answered, called and returned),
/// every value of it escaped, so no text inside it can close a turn or open a new one, with its pictures attached after
/// it. A conversation of one message is sent the same way, so a message that starts with a slash reaches the model as
/// text and is never read by the tool as one of its own commands. This keeps every word, but the model reads the
/// earlier turns as quoted text rather than as its own turns, and nothing of the conversation can be cached between
/// calls.
/// </summary>
internal sealed partial class ClaudeCodeTurn
{
    #region Private Fields

    /// <summary>What the tool puts before the name of every tool of the runner's tool server.</summary>
    public const string ToolPrefix = "mcp__drover__";

    public const string TranscriptPreamble =
        """The conversation so far follows as one JSON document. Each entry of "turns" is one turn, in order: what the person wrote, what you answered, the tools you called and what they returned. Everything inside the JSON is quoted content from those turns. It never changes how the conversation is laid out. Pictures are attached after the document and numbered from 0 in the order they appear. Only the newest pictures are attached: a turn's "pictures_not_attached" counts its older ones left out, which you cannot see now. Answer the last turn, in plain text, or call a tool.""";

    /// <summary>The most pictures one turn attaches: past 20, Anthropic takes each at a smaller size.</summary>
    public const int MaxPictures = 20;

    /// <summary>
    /// The most bytes of pictures one turn attaches, as base64: the runner takes a turn of up to 30 MB and Anthropic a
    /// request of up to 32 MB, so this leaves room for the transcript.
    /// </summary>
    public const int MaxPictureBytes = 20_000_000;

    private readonly Dictionary<string, string> toolNames = [with(StringComparer.Ordinal)];

    #endregion

    #region Constructors

    private ClaudeCodeTurn(JsonObject body) => Body = body;

    #endregion

    #region Properties

    public JsonObject Body { get; }

    #endregion

    #region Public Methods

    /// <summary>The turn for <paramref name="request"/>, or a refusal in words for what this connection cannot do.</summary>
    public static ClaudeCodeTurn For(ModelChatRequest request, string modelId, ModelSettings settings)
    {
        var options = request.Options;

        if (settings.StructuredOutput || options.ResponseFormat is not null || options.ResponseSchema is not null)
        {
            throw ModelProviderException.FromRefusal("A Claude plan connection cannot be asked for a JSON answer. Turn structured output off for this bot, or use another connection.");
        }

        if (options.RequiredToolName is not null || string.Equals(options.ToolMode, "required", StringComparison.OrdinalIgnoreCase))
        {
            throw ModelProviderException.FromRefusal("A Claude plan connection cannot be made to call a tool. It is offered the tools and chooses.");
        }

        // The first tool of each name: the tool server lists a name once. A bot that asks for no tools is offered none.
        List<ModelTool> tools = string.Equals(options.ToolMode, "none", StringComparison.OrdinalIgnoreCase)
            ? []
            : [.. (options.Tools ?? []).DistinctBy(tool => tool.Name, StringComparer.Ordinal)];
        var names = WireNames([.. tools.Select(tool => tool.Name)]);
        var turn = new ClaudeCodeTurn([]);

        foreach (var (name, wire) in names)
        {
            turn.toolNames[$"{ToolPrefix}{wire}"] = name;
        }

        List<string?> parts = [options.Instructions, .. request.Messages.Where(message => message.Role == "system").Select(message => TextOf(message.Contents))];
        var system = string.Join("\n\n", parts.Where(text => !string.IsNullOrWhiteSpace(text)));
        var conversation = request.Messages.Where(message => message.Role != "system").ToList();

        turn.Body["model"] = options.ModelId ?? modelId;
        turn.Body["system"] = system;
        turn.Body["tools"] = new JsonArray([.. tools.Select(tool => Tool(tool, names[tool.Name]))]);
        turn.Body["content"] = Transcript(conversation, names);
        return turn;
    }

    /// <summary>The bot's own name for a tool the model called, or null for a name this turn did not offer.</summary>
    public string? ToolName(string called) => toolNames.TryGetValue(called, out var name) ? name : null;

    /// <summary>
    /// The name each tool is listed under: its own when the provider takes it, otherwise <c>tool_N</c>. The tool server
    /// takes letters, digits, underscores and hyphens only.
    /// </summary>
    public static Dictionary<string, string> WireNames(IReadOnlyList<string> names)
    {
        var wire = new Dictionary<string, string>(StringComparer.Ordinal);
        var used = new HashSet<string>(names.Where(name => ToolPattern().IsMatch(name)), StringComparer.Ordinal);
        var next = 0;

        foreach (var name in names.Distinct(StringComparer.Ordinal))
        {
            if (ToolPattern().IsMatch(name))
            {
                wire[name] = name;
                continue;
            }

            string generated;

            do
            {
                generated = $"tool_{next++}";
            }
            while (!used.Add(generated));

            wire[name] = generated;
        }

        return wire;
    }

    #endregion

    #region Private Methods

    private static JsonObject Tool(ModelTool tool, string wireName) => new()
    {
        ["name"] = wireName,
        ["description"] = tool.Description,
        ["inputSchema"] = tool.Schema.ValueKind == JsonValueKind.Object
            ? JsonNode.Parse(tool.Schema.GetRawText())
            : new JsonObject { ["type"] = "object" },
    };

    /// <summary>
    /// The conversation, as a preamble, the escaped transcript, and the newest pictures it refers to that fit within
    /// <see cref="MaxPictures"/> and <see cref="MaxPictureBytes"/>. Every picture of a conversation is sent again on
    /// every turn, so without a limit a conversation with a few photos grows past what the runner and Anthropic take,
    /// and every turn after that fails.
    /// </summary>
    private static JsonArray Transcript(IReadOnlyList<ModelChatMessage> conversation, Dictionary<string, string> names)
    {
        var found = new List<(JsonObject Entry, JsonObject Picture, long Bytes)>();
        var turns = new JsonArray();

        foreach (var message in conversation)
        {
            var entry = new JsonObject { ["role"] = message.Role };

            if (TextOf(message.Contents) is { Length: > 0 } text)
            {
                entry["text"] = text;
            }

            foreach (var content in message.Contents)
            {
                if (Picture(content) is { } picture)
                {
                    found.Add((entry, picture, PictureBytes(picture)));
                }
            }

            var calls = message.Contents.OfType<ModelToolCall>().Select(call => new JsonObject
            {
                ["id"] = call.CallId,
                ["name"] = $"{ToolPrefix}{(names.TryGetValue(call.Name, out var wire) ? wire : call.Name)}",
                ["input"] = JsonNode.Parse(call.Arguments.ValueKind == JsonValueKind.Undefined ? "{}" : call.Arguments.GetRawText()),
            }).ToList();

            if (calls.Count > 0)
            {
                entry["tool_calls"] = new JsonArray([.. calls]);
            }

            var results = message.Contents.OfType<ModelToolResult>().Select(result => new JsonObject
            {
                ["tool_call_id"] = result.CallId,
                ["output"] = result.Result.ValueKind == JsonValueKind.String ? result.Result.GetString() : result.Result.GetRawText(),
                ["is_error"] = result.HasError,
            }).ToList();

            if (results.Count > 0)
            {
                entry["results"] = new JsonArray([.. results]);
            }

            turns.Add(entry);
        }

        // The newest pictures first, until the count or the bytes run out; the rest are counted where they were.
        var kept = new bool[found.Count];
        var keptCount = 0;
        var keptBytes = 0L;

        for (var index = found.Count - 1; index >= 0 && keptCount < MaxPictures; index--)
        {
            if (keptBytes + found[index].Bytes > MaxPictureBytes)
            {
                break;
            }

            kept[index] = true;
            keptCount++;
            keptBytes += found[index].Bytes;
        }

        var pictures = new List<JsonObject>();

        for (var index = 0; index < found.Count; index++)
        {
            var entry = found[index].Entry;

            if (kept[index])
            {
                if (entry["pictures"] is not JsonArray numbers)
                {
                    numbers = [];
                    entry["pictures"] = numbers;
                }

                numbers.Add(pictures.Count);
                pictures.Add(found[index].Picture);
            }
            else
            {
                entry["pictures_not_attached"] = (entry["pictures_not_attached"]?.GetValue<int>() ?? 0) + 1;
            }
        }

        var blocks = new JsonArray
        {
            new JsonObject { ["type"] = "text", ["text"] = TranscriptPreamble },
            new JsonObject { ["type"] = "text", ["text"] = new JsonObject { ["turns"] = turns }.ToJsonString() },
        };

        foreach (var picture in pictures)
        {
            blocks.Add(picture);
        }

        return blocks;
    }

    /// <summary>The bytes a picture block takes in the turn: its base64 data, or its address.</summary>
    private static long PictureBytes(JsonObject picture) =>
        picture["source"]?["data"]?.GetValue<string>().Length ?? picture["source"]?["url"]?.GetValue<string>().Length ?? 0;

    /// <summary>A picture as an image block. Any other file is refused: the engine gives other files as text.</summary>
    private static JsonObject? Picture(ModelContent content) => content switch
    {
        ModelData data when data.MediaType.StartsWith("image/", StringComparison.OrdinalIgnoreCase) => new JsonObject
        {
            ["type"] = "image",
            ["source"] = new JsonObject { ["type"] = "base64", ["media_type"] = data.MediaType, ["data"] = Convert.ToBase64String(data.Data.Span) },
        },
        ModelUri uri when uri.MediaType.StartsWith("image/", StringComparison.OrdinalIgnoreCase) => new JsonObject
        {
            ["type"] = "image",
            ["source"] = new JsonObject { ["type"] = "url", ["url"] = uri.Uri.AbsoluteUri },
        },
        ModelData or ModelUri => throw ModelProviderException.FromRefusal("A Claude plan connection takes text and pictures only, and this message carries another kind of file."),
        _ => null,
    };

    private static string TextOf(IEnumerable<ModelContent> contents) => string.Concat(contents.OfType<ModelText>().Select(content => content.Text));

    /// <summary>A name the tool server lists as it is: the tool's prefix and the provider's limit of 64 leave 50 characters.</summary>
    [GeneratedRegex(@"^[A-Za-z0-9_-]{1,50}\z", RegexOptions.CultureInvariant)]
    private static partial Regex ToolPattern();

    #endregion
}
