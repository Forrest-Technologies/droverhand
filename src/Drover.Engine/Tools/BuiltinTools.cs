namespace Drover.Engine.Tools;

/// <summary>The built-in tools Phase 0 ships, so a bot's tool loop can be used before any tool server is connected.</summary>
public static class BuiltinTools
{
    #region Properties

    /// <summary>
    /// The built-in tools every new bot starts with as Allow, subject to effective grants. These conversation reads
    /// stay in the active thread. Reads beyond it require an explicit decision before joining this list.
    /// </summary>
    public static IReadOnlyList<string> GrantedToNewBots { get; } =
        [
            "time.now",
            ConversationCards.ShowName,
            ConversationReply.Name,
            DelegateTool.MessageBotName,
            .. ConversationTools.Names,
            .. MemoryTools.Names,
            .. PlanTools.Names,
            .. AutomationTools.AllowedByDefault,
        ];

    /// <summary>
    /// The built-in tools a bot a person creates at the top of the tree is granted as well, as ask, so a person
    /// approves each use. The first bot of a space leads its crew: told which bots are needed, it makes them beneath
    /// itself. A bot beneath a parent, made by a person or by a bot, is not granted these; a person grants them where
    /// they are wanted. Adding a name here is a product decision too.
    /// </summary>
    public static IReadOnlyList<string> AskedOfNewTopBots { get; } = CrewTools.Names;

    #endregion

    #region Public Methods

    public static IServiceCollection AddBuiltinTools(this IServiceCollection services) =>
        services
            .AddSingleton(provider => TimeNow(provider.GetRequiredService<TimeProvider>()))
            .AddCrewTools()
            .AddDelegateTool()
            .AddMemoryTools()
            .AddPlanTools()
            .AddConversationTools()
            .AddAutomationTools()
            .AddConversationCards()
            .AddConnectorTools()
            .AddSingleton(_ => ConversationReply.Tool());

    /// <summary><c>time.now</c>: the current time, in UTC and in a time zone the model may name. Reads nothing else.</summary>
    public static BuiltinTool TimeNow(TimeProvider time) =>
        new(
            "time.now",
            "Current time",
            "Returns the current date and time in UTC, and in a time zone when one is given by its IANA name, for example Europe/Berlin.",
            JsonElement.Parse(
                """
                {
                  "type": "object",
                  "properties": {
                    "time_zone": { "type": "string", "description": "An IANA time zone name, for example America/New_York." }
                  }
                }
                """),
            ToolSensitivity.Read,
            (call, _) => Task.FromResult(ReadTime(time, call.Arguments)))
        {
            Risk = ToolRisk.Contained,
        };

    #endregion

    #region Private Methods

    private static JsonElement ReadTime(TimeProvider time, JsonElement arguments)
    {
        var now = time.GetUtcNow();
        var zoneName = arguments.ValueKind is JsonValueKind.Object
            && arguments.TryGetProperty("time_zone", out var named) && named.ValueKind is JsonValueKind.String
                ? named.GetString()
                : null;

        if (string.IsNullOrWhiteSpace(zoneName))
        {
            return JsonSerializer.SerializeToElement(new { utc = now.ToString("O", CultureInfo.InvariantCulture) });
        }

        if (!TimeZoneInfo.TryFindSystemTimeZoneById(zoneName, out var zone))
        {
            return JsonSerializer.SerializeToElement(new
            {
                utc = now.ToString("O", CultureInfo.InvariantCulture),
                error = $"The time zone {zoneName} is not known. Use an IANA name such as Europe/Berlin.",
            });
        }

        return JsonSerializer.SerializeToElement(new
        {
            utc = now.ToString("O", CultureInfo.InvariantCulture),
            local = TimeZoneInfo.ConvertTime(now, zone).ToString("O", CultureInfo.InvariantCulture),
            time_zone = zone.Id,
        });
    }

    #endregion
}
