namespace Drover.Engine.Sandboxes;

/// <summary>
/// The computer tools: a bot sees its sandbox's screen, drives it with the mouse and keyboard, and asks a person to
/// take it over when only a person should act there (a sign-in, a passkey, a check that a human is present). They are
/// registered with the sandbox tools, only on a server with a sandbox provider, and no new bot is granted them. Each is
/// offered to a model only when its bot's sandbox has a screen, the deployment allows one, and the bot's model can see
/// images or another model is set to read the screen for it; every call goes through the tool gate like any other.
/// Each works in the bot's own sandbox only.
/// </summary>
public static class ComputerTools
{
    #region Private Fields

    private const string NewSandboxNote = "This is a new sandbox: the one this bot used before was replaced, and its files and windows with it.";

    private static readonly JsonSerializerOptions resultJson = new() { DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull };

    private static readonly string screen = $"The screen is {DesktopCommands.ScreenWidth} by {DesktopCommands.ScreenHeight} pixels; x runs from the left edge, y from the top.";

    #endregion

    #region Properties

    /// <summary>The tool a bot calls to ask a person to take over its screen. Its call waits like an approval.</summary>
    public const string HandoverName = "computer.handover";

    public const string AskSecretName = "computer.ask_secret";

    public const int MaxHandoverReasonCharacters = 300;

    public const int MaxSecretLabelCharacters = 120;

    public static IReadOnlyList<string> Names { get; } =
        [
            "computer.screenshot",
            "computer.click",
            "computer.type",
            "computer.key",
            "computer.scroll",
            HandoverName,
            AskSecretName,
        ];

    #endregion

    #region Public Methods

    /// <summary>Registers the seven tools. Needs the <see cref="SandboxBroker"/>.</summary>
    public static IServiceCollection AddComputerTools(this IServiceCollection services)
    {
        services.TryAddSingleton<ScreenDescriber>();
        services.AddSingleton(provider => Screenshot(provider.GetRequiredService<SandboxBroker>(), provider.GetRequiredService<ScreenDescriber>()));
        services.AddSingleton(provider => Click(provider.GetRequiredService<SandboxBroker>()));
        services.AddSingleton(provider => Type(provider.GetRequiredService<SandboxBroker>()));
        services.AddSingleton(provider => Key(provider.GetRequiredService<SandboxBroker>()));
        services.AddSingleton(provider => Scroll(provider.GetRequiredService<SandboxBroker>()));
        services.AddSingleton(Handover());
        services.AddSingleton(provider => AskSecret(provider.GetRequiredService<SandboxBroker>()));
        return services;
    }

    public static bool IsComputerTool(string name) => Names.Contains(name, StringComparer.Ordinal);

    /// <summary>True for a call of the tool that asks a person to take over, by its name in the catalog or as the model calls it.</summary>
    public static bool IsHandover(string toolName) => toolName is HandoverName || toolName == BuiltinTool.ModelName(HandoverName);

    public static bool IsAskSecret(string toolName) =>
        toolName is AskSecretName || toolName == BuiltinTool.ModelName(AskSecretName);

    public static bool HoldsScreen(string toolName) => IsHandover(toolName) || IsAskSecret(toolName);

    /// <summary>
    /// The screenshot. Read by the bot's own model, the picture is attached for its next call. With a model set to read
    /// the screen for the bot, that model describes it and the bot gets the description in words: the picture never
    /// reaches the bot's model. If the reader cannot answer, the bot is told why, no other model sees the picture, and
    /// the picture is kept in the sandbox for the bot to share with the person.
    /// </summary>
    public static BuiltinTool Screenshot(SandboxBroker broker, ScreenDescriber describer) =>
        new(
            "computer.screenshot",
            "Take a screenshot",
            $"Takes a screenshot of this bot's sandbox screen, with the pointer. You see the picture with your next answer, once; take a new one to see the screen again. When another model reads the screen for this bot, you get its description in words instead, with the centre of each thing you can click or type into, and question tells it what to look for. {screen}",
            Schema(
                $$"""
                "question": { "type": "string", "maxLength": {{ScreenDescriber.MaxQuestionCharacters}}, "description": "What to look for, when another model reads the screen for this bot. Ignored when you see the picture yourself." }
                """),
            ToolSensitivity.Read,
            async (call, cancellationToken) =>
            {
                var question = ScreenDescriber.ReadQuestion(call.Arguments);
                var reader = await describer.FindReader(call, cancellationToken);

                if (reader is null && !call.ModelSeesImages)
                {
                    throw new BuiltinToolException("This bot's model cannot read images and no model is set to read the screen for it, so a screenshot cannot be shown. A person can set one in the bot's Model settings.");
                }

                var shot = await broker.Screenshot(call, cancellationToken);

                if (reader is null)
                {
                    call.Attach(new ToolImage(shot.Png, "image/png"));
                    call.PreviewScreen(shot.Png);
                    return Result(new { screenshot = "attached", width = shot.Width, height = shot.Height, note = Note(shot.NewSandbox) });
                }

                string description;

                try
                {
                    description = await describer.Describe(call, reader, shot, question, cancellationToken);
                }
                catch (BuiltinToolException unread)
                {
                    return await Undescribed(broker, call, shot, unread, cancellationToken);
                }

                call.PreviewScreen(shot.Png);
                return Result(new { screenshot = "described", width = shot.Width, height = shot.Height, description, note = Note(shot.NewSandbox) });
            })
        {
            Risk = ToolRisk.Risky,
        };

    public static BuiltinTool Click(SandboxBroker broker) =>
        new(
            "computer.click",
            "Click on the screen",
            $"Moves the pointer to a point on this bot's sandbox screen and clicks there. {screen}",
            Schema(
                """
                "x": { "type": "integer", "minimum": 0, "maximum": 1023 },
                "y": { "type": "integer", "minimum": 0, "maximum": 767 },
                "button": { "type": "string", "enum": ["left", "right", "middle"], "description": "Left when left out." },
                "double": { "type": "boolean", "description": "Click twice, as for opening a file." }
                """,
                "x",
                "y"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var arguments = call.Arguments;
                var command = DesktopCommands.Click(
                    Integer(arguments, "x") ?? throw Missing("x"),
                    Integer(arguments, "y") ?? throw Missing("y"),
                    Word<MouseButton>(arguments, "button") ?? MouseButton.Left,
                    Flag(arguments, "double"));
                return Done(await broker.Act(call, command, "click there", cancellationToken));
            })
        {
            Risk = ToolRisk.Risky,
        };

    public static BuiltinTool Type(SandboxBroker broker) =>
        new(
            "computer.type",
            "Type text",
            $"Types text into the focused window. A new line presses Enter. If a website or app needs a password, ask the person to sign in at the screen with {HandoverName}, and never type a password yourself or ask for it in the conversation. Continue once they hand the screen back.",
            Schema(
                $$"""
                "text": { "type": "string", "minLength": 1, "maxLength": {{DesktopCommands.MaxTypedCharacters}} }
                """,
                "text"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var text = call.Arguments.ValueKind is JsonValueKind.Object
                    && call.Arguments.TryGetProperty("text", out var value)
                    && value.ValueKind is JsonValueKind.String
                        ? value.GetString() ?? string.Empty
                        : throw Missing("text");
                return Done(await broker.Act(call, DesktopCommands.Type(text), "type the text", cancellationToken));
            })
        {
            Risk = ToolRisk.Risky,
        };

    public static BuiltinTool Key(SandboxBroker broker) =>
        new(
            "computer.key",
            "Press keys",
            $"Presses keys together on this bot's sandbox screen and lets them go, such as [\"ctrl\", \"l\"] or [\"enter\"]. Keys are letters, digits, and: {string.Join(", ", DesktopCommands.KeyNames.Where(name => name.Length > 1))}.",
            Schema(
                $$"""
                "keys": { "type": "array", "items": { "type": "string" }, "minItems": 1, "maxItems": {{DesktopCommands.MaxKeysAtOnce}} }
                """,
                "keys"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var keys = call.Arguments.ValueKind is JsonValueKind.Object
                    && call.Arguments.TryGetProperty("keys", out var value)
                    && value.ValueKind is JsonValueKind.Array
                    && value.EnumerateArray().All(key => key.ValueKind is JsonValueKind.String)
                        ? value.EnumerateArray().Select(key => key.GetString() ?? string.Empty).ToList()
                        : throw new BuiltinToolException("The argument keys is required and is a list of key names.");
                return Done(await broker.Act(call, DesktopCommands.Key(keys), "press the keys", cancellationToken));
            })
        {
            Risk = ToolRisk.Risky,
        };

    public static BuiltinTool Scroll(SandboxBroker broker) =>
        new(
            "computer.scroll",
            "Scroll",
            $"Scrolls with the mouse wheel on this bot's sandbox screen, at a point when x and y are given and where the pointer is when not. {screen}",
            Schema(
                $$"""
                "direction": { "type": "string", "enum": ["up", "down", "left", "right"] },
                "amount": { "type": "integer", "minimum": 1, "maximum": {{DesktopCommands.MaxScrollClicks}}, "description": "Wheel clicks. 3 when left out." },
                "x": { "type": "integer", "minimum": 0, "maximum": 1023 },
                "y": { "type": "integer", "minimum": 0, "maximum": 767 }
                """,
                "direction"),
            ToolSensitivity.Write,
            async (call, cancellationToken) =>
            {
                var arguments = call.Arguments;
                var command = DesktopCommands.Scroll(
                    Word<ScrollDirection>(arguments, "direction") ?? throw Missing("direction"),
                    Integer(arguments, "amount") ?? 3,
                    Integer(arguments, "x"),
                    Integer(arguments, "y"));
                return Done(await broker.Act(call, command, "scroll", cancellationToken));
            })
        {
            Risk = ToolRisk.Risky,
        };

    /// <summary>
    /// The bot asks a person to take over its screen, for a reason it gives, and waits. The call always waits for a
    /// person, like an approval, whatever its grant says. The person answers from the conversation: "I'm done" lets
    /// this run, and its result says so; "I could not do it" is answered on the call's row, with the person's line.
    /// Nothing the person does on the screen is part of either.
    /// </summary>
    public static BuiltinTool Handover() =>
        new(
            HandoverName,
            "Ask a person to take over the screen",
            "Asks the person you work for to take over this bot's sandbox screen and waits until they hand it back. Use it for what only a person should do on the screen: a sign-in, a passkey, a check that a human is there. Give the reason in a short sentence. While they have the screen your other computer tools are refused. The result says whether they finished or could not, with anything they told you; take a screenshot to see the screen after.",
            Schema(
                $$"""
                "reason": { "type": "string", "minLength": 1, "maxLength": {{MaxHandoverReasonCharacters}}, "description": "What the person should do on the screen, and why, in one short sentence." }
                """,
                "reason"),
            ToolSensitivity.Read,
            (_, _) => Task.FromResult(Result(new { done = true, note = "The person says they are done at the screen. Take a screenshot to see it." })))
        {
            Risk = ToolRisk.Risky,
            AlwaysAsks = true,
        };

    /// <summary>Asks the run's principal to provide one masked value for the server to type on the screen.</summary>
    public static BuiltinTool AskSecret(SandboxBroker broker) =>
        new(
            AskSecretName,
            "Ask for a secret to type on the screen",
            $$"""
            Asks the person you work for for one secret to type into a field on this bot's sandbox screen, then waits.
            Use this instead of {{HandoverName}} when the only work for them is a value in one field. Never ask for a
            secret in the conversation. Give a short plain label for the value, and the field's x and y point. Set
            submit to true only to press Enter after typing. Take a screenshot after to see the result. {{screen}}
            """,
            Schema(
                $$"""
                "label": {
                  "type": "string",
                  "minLength": 1,
                  "maxLength": {{MaxSecretLabelCharacters}},
                  "description": "What the value is, as plain text the person will see. Do not include the value."
                },
                "x": { "type": "integer", "minimum": 0, "maximum": 1023 },
                "y": { "type": "integer", "minimum": 0, "maximum": 767 },
                "submit": { "type": "boolean", "description": "Press Enter after typing. False when left out." }
                """,
                "label",
                "x",
                "y"),
            ToolSensitivity.Write,
            (_, _) => throw new BuiltinToolException(
                "A secret request is answered only by its private secret-input card."))
        {
            Risk = ToolRisk.Risky,
            AlwaysAsks = true,
            DescribeForApproval = (call, cancellationToken) => broker.DescribeSecret(call, cancellationToken),
        };

    public static SecretInputArguments ReadSecret(JsonElement arguments)
    {
        var label = arguments.ValueKind is JsonValueKind.Object
            && arguments.TryGetProperty("label", out var labelValue)
            && labelValue.ValueKind is JsonValueKind.String
            ? labelValue.GetString()?.Trim()
            : null;

        if (string.IsNullOrWhiteSpace(label) || label.Length > MaxSecretLabelCharacters)
        {
            throw new BuiltinToolException(
                $"The argument label is 1 to {MaxSecretLabelCharacters} plain-text characters long.");
        }

        var x = Integer(arguments, "x") ?? throw Missing("x");
        var y = Integer(arguments, "y") ?? throw Missing("y");
        DesktopCommands.CheckPoint(x, y);
        return new SecretInputArguments(label, x, y, Flag(arguments, "submit"));
    }

    /// <summary>The person's answer when they could not do what the bot asked, as the call's result.</summary>
    public static JsonElement CouldNot(string? said) =>
        Result(new { done = false, note = "The person could not do it.", said = string.IsNullOrWhiteSpace(said) ? null : said.Trim() });

    #endregion

    #region Arguments

    /// <summary>
    /// The result of a screenshot the reader could not describe: why, in the reader's words, and where the picture is
    /// kept in the sandbox, so the bot can share it with the person. When it cannot be kept either, an error that says both.
    /// </summary>
    private static async Task<JsonElement> Undescribed(
        SandboxBroker broker, BuiltinToolCall call, SandboxScreenshot shot, BuiltinToolException unread, CancellationToken cancellationToken)
    {
        string saved;

        try
        {
            saved = await broker.KeepScreenshot(call, shot, cancellationToken);
        }
        catch (BuiltinToolException unkept)
        {
            throw new BuiltinToolException($"{unread.Message} The screenshot could not be kept in the sandbox either: {unkept.Message}");
        }

        return Result(new
        {
            screenshot = "not described",
            width = shot.Width,
            height = shot.Height,
            reader = unread.Message,
            saved,
            next = $"The picture is saved in the sandbox at {saved}, under the home folder. To show it to the person, share it with {BuiltinTool.ModelName(SandboxTools.ShareFileName)}.",
            note = Note(shot.NewSandbox),
        });
    }

    private static JsonElement Done(bool newSandbox) => Result(new { done = true, note = Note(newSandbox) });

    private static string? Note(bool newSandbox) => newSandbox ? NewSandboxNote : null;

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

    internal static BuiltinToolException Missing(string name) => new($"The argument {name} is required.");

    /// <summary>A whole number, or null when the argument is left out. Any other value is refused.</summary>
    internal static int? Integer(JsonElement arguments, string name)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        return value.ValueKind is JsonValueKind.Number && value.TryGetInt32(out var number)
            ? number
            : throw new BuiltinToolException($"The argument {name} is a whole number.");
    }

    /// <summary>One of an enumeration's names in lower case, or null when the argument is left out.</summary>
    internal static T? Word<T>(JsonElement arguments, string name)
        where T : struct, Enum
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        return value.ValueKind is JsonValueKind.String
            && Enum.GetNames<T>().FirstOrDefault(known => string.Equals(known, value.GetString(), StringComparison.OrdinalIgnoreCase)) is { } found
                ? Enum.Parse<T>(found)
                : throw new BuiltinToolException($"The argument {name} is one of: {string.Join(", ", Enum.GetNames<T>().Select(known => known.ToLowerInvariant()))}.");
    }

    internal static bool Flag(JsonElement arguments, string name) =>
        arguments.ValueKind is JsonValueKind.Object && arguments.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.True;

    #endregion

    #region Nested Types

    public sealed record SecretInputArguments(string Label, int X, int Y, bool Submit);

    #endregion
}
