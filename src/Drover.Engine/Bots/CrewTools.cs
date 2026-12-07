namespace Drover.Engine.Bots;

/// <summary>
/// The four crew tools: a bot lists, makes, changes, and removes the bots beneath it. They are on every server, so
/// each is a catalog row, off until granted and narrowed by every grant above like any other tool, and every call
/// passes the tool gate and its approval. What a call may touch is decided by <see cref="CrewService"/> from the
/// run's own bot, inside one short transaction as the run's person; the ids the model names are only what it asks for.
/// </summary>
public static class CrewTools
{
    #region Private Fields

    private const string BotIdProperty =
        """
        "bot_id": { "type": "string", "format": "uuid", "description": "The id of a bot beneath this one, as crew_list gives it." }
        """;

    private const string ModelProperty =
        """
        "model": { "type": "string", "description": "Model id or display name from any usable model connection in this space. Leave out to keep the default model." }
        """;

    private const string ConnectionProperty =
        """
        "connection": { "type": "string", "description": "Optional model connection id or name when selecting a model. Leave out when the model name identifies one connection." }
        """;

    private const string ToolsProperty =
        """
        "tools": { "type": "array", "items": { "type": "string" }, "description": "Tool names or capability names to grant the bot (for example web.search, web.fetch, web, sandbox, computer use, desktop, image, or connected tool names). Choose sensible tools for the bot's purpose and include any tools the person asked for." }
        """;

    private static readonly JsonSerializerOptions resultJson = new() { DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull };

    #endregion

    #region Properties

    public static IReadOnlyList<string> Names { get; } = ["crew.list", "crew.add", "crew.change", "crew.remove"];

    #endregion

    #region Public Methods

    public static IServiceCollection AddCrewTools(this IServiceCollection services)
    {
        services.AddScoped<CrewService>();
        services.AddSingleton(_ => ListCrew());
        services.AddSingleton(_ => AddToCrew());
        services.AddSingleton(_ => ChangeCrew());
        return services.AddSingleton(_ => RemoveFromCrew());
    }

    public static bool IsCrewTool(string name) => Names.Contains(name, StringComparer.Ordinal);

    public static BuiltinTool ListCrew() =>
        new(
            "crew.list",
            "List the crew",
            "Lists the bots beneath this bot, at every depth, nearest first: each one's id, name, handle, what it is for, model, status, and the id of the bot it sits beneath.",
            JsonElement.Parse("""{ "type": "object", "properties": {} }"""),
            ToolSensitivity.Read,
            async (call, cancellationToken) =>
            {
                var crew = await call.Tenant.Transact(
                    services => services.GetRequiredService<CrewService>().List(call.BotId, cancellationToken),
                    cancellationToken);
                return Result(new { bots = crew.Select(Describe) });
            })
        {
            Risk = ToolRisk.Contained,
        };

    public static BuiltinTool AddToCrew() =>
        new(
            "crew.add",
            "Make a bot",
            "Makes a new bot beneath this bot, or beneath a bot already beneath it. Pass model (and optional connection) to pick any usable model in the space, or leave them out to use this bot's model. Pass tools to grant the tools and capabilities appropriate for the new bot's purpose plus any tools the person asked for, rather than leaving it bare and handing out a manual setup checklist. A bot can only grant tools it holds itself. A person is asked once to approve each new bot, its model, and its requested tools before it is made. Returns the new bot with its resolved model, connection, and tools.",
            Schema(
                $$"""
                "name": { "type": "string", "description": "The new bot's name." },
                "description": { "type": "string", "description": "What the new bot is for, in a sentence or two other bots can read." },
                "instructions": { "type": "string", "description": "How the new bot works: the instructions it follows." },
                "parent_id": { "type": "string", "format": "uuid", "description": "The id of a bot beneath this one to put the new bot beneath. Leave it out to put it directly beneath this bot." },
                {{ModelProperty.Trim()}},
                {{ConnectionProperty.Trim()}},
                {{ToolsProperty.Trim()}}
                """,
                "name", "description", "instructions"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var arguments = call.Arguments;
                var addition = new CrewAddition(
                    Required(arguments, "name"),
                    Optional(arguments, "description") ?? string.Empty,
                    Optional(arguments, "instructions") ?? string.Empty,
                    OptionalId(arguments, "parent_id"),
                    Optional(arguments, "model"),
                    Optional(arguments, "connection"),
                    OptionalTools(arguments));
                var made = await call.Tenant.Transact(
                    services => services.GetRequiredService<CrewService>().Add(call.BotId, addition, cancellationToken),
                    cancellationToken);
                return Result(Describe(made));
            })
        {
            Risk = ToolRisk.Risky,
            AlwaysAsks = true,
            RefuseBeforeAsking = (call, cancellationToken) => RefuseDesktopGrant(
                call, LenientId(call.Arguments, "parent_id"), targetId: null, cancellationToken),
            DescribeForApproval = (call, cancellationToken) => call.Tenant.Transact(
                services => services.GetRequiredService<CrewService>().DescribeAddition(call.BotId, LenientAddition(call.Arguments), cancellationToken),
                cancellationToken),
        };

    public static BuiltinTool ChangeCrew() =>
        new(
            "crew.change",
            "Change a bot",
            "Changes a bot beneath this bot: its name, what it is for, its instructions, its model or connection, its granted tools, or whether it is paused. A part left out stays as it is. Pass model (and optional connection) to change the bot's model, and pass tools to grant tools or capabilities directly instead of asking the person to turn them on by hand. A bot can only grant tools it holds itself; gated tools ask the person once for approval. Returns the updated bot with its resolved model, connection, and tools.",
            Schema(
                $$"""
                {{BotIdProperty.Trim()}},
                "name": { "type": "string", "description": "The bot's new name." },
                "description": { "type": "string", "description": "What the bot is for, in a sentence or two other bots can read." },
                "instructions": { "type": "string", "description": "The instructions the bot follows, in full." },
                {{ModelProperty.Trim()}},
                {{ConnectionProperty.Trim()}},
                {{ToolsProperty.Trim()}},
                "status": { "type": "string", "enum": ["active", "paused"], "description": "paused stops the bot from working until it is made active again." }
                """,
                "bot_id"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var arguments = call.Arguments;
                var targetId = RequiredId(arguments, "bot_id");
                var change = new CrewChange(
                    Optional(arguments, "name"),
                    Optional(arguments, "description", allowEmpty: true),
                    Optional(arguments, "instructions", allowEmpty: true),
                    Status(arguments),
                    Optional(arguments, "model"),
                    Optional(arguments, "connection"),
                    OptionalTools(arguments));
                var changed = await call.Tenant.Transact(
                    services => services.GetRequiredService<CrewService>().Change(call.BotId, targetId, change, cancellationToken),
                    cancellationToken);
                return Result(Describe(changed));
            })
        {
            Risk = ToolRisk.Risky,
            RefuseBeforeAsking = (call, cancellationToken) => RefuseDesktopGrant(
                call, parentId: null, LenientId(call.Arguments, "bot_id"), cancellationToken),
            RequiresApprovalForCall = async (call, cancellationToken) =>
            {
                if (LenientId(call.Arguments, "bot_id") is not { } targetId)
                {
                    return false;
                }

                var change = LenientChange(call.Arguments);
                return change.Tools is { Count: > 0 }
                    && await call.Tenant.Transact(
                        services => services.GetRequiredService<CrewService>().ChangeRequiresApproval(call.BotId, targetId, change, cancellationToken),
                        cancellationToken);
            },
            DescribeForApproval = async (call, cancellationToken) =>
            {
                if (LenientId(call.Arguments, "bot_id") is not { } targetId)
                {
                    return [];
                }

                return await call.Tenant.Transact(
                    services => services.GetRequiredService<CrewService>().DescribeChange(call.BotId, targetId, LenientChange(call.Arguments), cancellationToken),
                    cancellationToken);
            },
        };

    public static BuiltinTool RemoveFromCrew() =>
        new(
            "crew.remove",
            "Remove a bot",
            "Removes a bot beneath this bot. It stops working; its conversations are kept, and a person can still read them. If it has bots beneath it, first ask the person whether those are removed with it or kept, and pass their answer as beneath; never choose for them.",
            Schema(
                $$"""
                {{BotIdProperty.Trim()}},
                "beneath": { "type": "string", "enum": ["remove", "keep"], "description": "Only when the bot has bots beneath it, and only as the person chose: remove takes them all with it; keep moves them up beneath the bot it sat beneath." }
                """,
                "bot_id"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var targetId = RequiredId(call.Arguments, "bot_id");
                var beneath = Beneath(call.Arguments);
                var removal = await call.Tenant.Transact(
                    services => services.GetRequiredService<CrewService>().Remove(call.BotId, targetId, beneath, cancellationToken),
                    cancellationToken);
                var moved = removal.Beneath.Count > 0 ? removal.Beneath : null;
                return Result(new
                {
                    id = removal.Bot!.Id,
                    name = removal.Bot.Name,
                    status = Words.Of(removal.Bot.Status),
                    beneath = moved is null || beneath is not { } chosen ? null : Words.Of(chosen),
                    bots_beneath = moved,
                });
            })
        {
            Risk = ToolRisk.Risky,
        };

    #endregion

    #region Arguments

    private static object Describe(Bot bot) => new
    {
        id = bot.Id,
        name = bot.Name,
        handle = bot.Handle,
        description = bot.DescriptionForBots,
        model = bot.Model,
        status = Words.Of(bot.Status),
        parent_id = bot.ParentBotId,
    };

    private static object Describe(CrewBotResult result) => new
    {
        id = result.Bot.Id,
        name = result.Bot.Name,
        handle = result.Bot.Handle,
        description = result.Bot.DescriptionForBots,
        status = Words.Of(result.Bot.Status),
        parent_id = result.Bot.ParentBotId,
        model = result.Bot.Model,
        model_name = result.ModelDisplayName,
        connection_id = result.Bot.ModelConnectionId,
        connection = string.IsNullOrWhiteSpace(result.ConnectionName) ? null : result.ConnectionName,
        tools = result.Tools.Count > 0 ? result.Tools : null,
        sandbox = result.Bot.SandboxPolicy is SandboxPolicy.None ? null : Words.Of(result.Bot.SandboxPolicy),
        desktop = result.Bot.SandboxSettings.Desktop ? true : (bool?)null,
    };

    /// <summary>A result as the model reads it. A field with nothing to say is left out.</summary>
    private static JsonElement Result(object value) => JsonSerializer.SerializeToElement(value, resultJson);

    private static JsonElement Schema(string properties, params string[] required) =>
        JsonElement.Parse(
            $$"""
            {
              "type": "object",
              "properties": {
                {{properties.Trim()}}
              },
              "required": [{{string.Join(", ", required.Select(name => $"\"{name}\""))}}]
            }
            """);

    private static Task<string?> RefuseDesktopGrant(
        BuiltinToolCall call, Guid? parentId, Guid? targetId, CancellationToken cancellationToken) =>
        OptionalTools(call.Arguments, lenient: true) is { Count: > 0 } requested
            ? call.Tenant.Transact(
                services => services.GetRequiredService<CrewService>()
                    .DesktopGrantRefusal(call.BotId, requested, parentId, targetId, cancellationToken),
                cancellationToken)
            : Task.FromResult<string?>(null);

    private static CrewAddition LenientAddition(JsonElement arguments) =>
        new(
            Optional(arguments, "name") ?? string.Empty,
            Optional(arguments, "description") ?? string.Empty,
            Optional(arguments, "instructions") ?? string.Empty,
            LenientId(arguments, "parent_id"),
            Optional(arguments, "model"),
            Optional(arguments, "connection"),
            OptionalTools(arguments, lenient: true));

    private static CrewChange LenientChange(JsonElement arguments) =>
        new(
            Optional(arguments, "name"),
            Optional(arguments, "description", allowEmpty: true),
            Optional(arguments, "instructions", allowEmpty: true),
            LenientStatus(arguments),
            Optional(arguments, "model"),
            Optional(arguments, "connection"),
            OptionalTools(arguments, lenient: true));

    private static string Required(JsonElement arguments, string name) =>
        Optional(arguments, name) ?? throw new BuiltinToolException($"The argument {name} is required and must be text.");

    private static string? Optional(JsonElement arguments, string name, bool allowEmpty = false) =>
        arguments.ValueKind is JsonValueKind.Object
        && arguments.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.String
        && value.GetString() is { } text
        && (allowEmpty || !string.IsNullOrWhiteSpace(text))
            ? text
            : null;

    private static List<string>? OptionalTools(JsonElement arguments, bool lenient = false)
    {
        if (arguments.ValueKind is not JsonValueKind.Object
            || !arguments.TryGetProperty("tools", out var value)
            || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        if (value.ValueKind is JsonValueKind.String)
        {
            var single = value.GetString()?.Trim();

            if (string.IsNullOrEmpty(single))
            {
                return null;
            }

            return [single];
        }

        if (value.ValueKind is not JsonValueKind.Array
            || value.EnumerateArray().Any(item => item.ValueKind is not JsonValueKind.String))
        {
            return lenient
                ? null
                : throw new BuiltinToolException("The argument tools must be a list of tool or capability names.");
        }

        List<string> items =
        [
            .. value.EnumerateArray()
                .Select(item => item.GetString()?.Trim())
                .Where(text => !string.IsNullOrEmpty(text))
                .OfType<string>(),
        ];
        return items.Count == 0 ? null : items;
    }

    private static Guid RequiredId(JsonElement arguments, string name) =>
        OptionalId(arguments, name) ?? throw new BuiltinToolException($"The argument {name} is required and must be a bot's id, as crew_list gives it.");

    private static Guid? OptionalId(JsonElement arguments, string name) =>
        Optional(arguments, name) is not { } text
            ? null
            : Guid.TryParse(text.Trim(), out var id)
                ? id
                : throw new BuiltinToolException($"The argument {name} must be a bot's id, as crew_list gives it.");

    private static Guid? LenientId(JsonElement arguments, string name) =>
        Optional(arguments, name) is { } text && Guid.TryParse(text.Trim(), out var id) ? id : null;

    private static BotsBeneath? Beneath(JsonElement arguments) =>
        Optional(arguments, "beneath") is not { } word
            ? null
            : Words.Read<BotsBeneath>(word) ?? throw new BuiltinToolException("The argument beneath is remove or keep, as the person chose.");

    private static BotStatus? Status(JsonElement arguments) =>
        Optional(arguments, "status") switch
        {
            null => null,
            "active" => BotStatus.Active,
            "paused" => BotStatus.Paused,
            _ => throw new BuiltinToolException("The argument status is active or paused."),
        };

    private static BotStatus? LenientStatus(JsonElement arguments) =>
        Optional(arguments, "status") switch
        {
            "active" => BotStatus.Active,
            "paused" => BotStatus.Paused,
            _ => null,
        };

    #endregion
}
