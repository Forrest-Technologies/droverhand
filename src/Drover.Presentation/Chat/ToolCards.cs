namespace Drover.Ui.Chat;

/// <summary>
/// Words for tool calls: what a call did in plain terms, its arguments on one line, and its result. Drover's own
/// tools are named in words; any other tool goes by the title its definition gives, or by its name.
/// </summary>
public static partial class ToolCards
{
    #region Private Fields

    // Shown as text on screen, never placed in markup or a script, so characters are written as themselves.
    private static readonly JsonSerializerOptions indented = new()
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private static readonly ConditionalWeakTable<ToolCallView, CachedCard> cards = [];

    private static readonly ConditionalWeakTable<PartView, CachedCall> partCalls = [];

    private static readonly JsonSerializerOptions cardJson = new() { AllowOutOfOrderMetadataProperties = true };

    private static readonly Dictionary<string, ToolWords> builtIn = Known(
        ("sandbox.run", new("Running a command", "Ran a command", "run a command")),
        ("sandbox.read_file", new("Reading a file", "Read a file", "read a file")),
        ("sandbox.write_file", new("Writing a file", "Wrote a file", "write a file")),
        ("sandbox.list_files", new("Listing files", "Listed files", "list files")),
        ("sandbox.share_file", new("Sharing a file", "Shared a file", "share a file")),
        ("local.run", new("Running a command on your computer", "Ran a command on your computer", "run a command on your computer")),
        ("local.read_file", new("Reading a file on your computer", "Read a file on your computer", "read a file on your computer")),
        ("local.write_file", new("Writing a file on your computer", "Wrote a file on your computer", "write a file on your computer")),
        ("local.list_files", new("Listing files on your computer", "Listed files on your computer", "list files on your computer")),
        ("local.browser", new("Using your browser", "Used your browser", "use your browser")),
        ("local.agent", new("Asking an agent on your computer", "Asked an agent on your computer", "ask an agent on your computer")),
        ("local.pilot", new("Working through a plan on your screen", "Worked through a plan on your screen", ScreenAsk)),
        ("computer.screenshot", new("Taking a screenshot", "Took a screenshot", "take a screenshot")),
        ("computer.click", new("Clicking", "Clicked", "click")),
        ("computer.type", new("Typing", "Typed", "type")),
        ("computer.key", new("Pressing keys", "Pressed keys", "press keys")),
        ("computer.scroll", new("Scrolling", "Scrolled", "scroll")),
        ("computer.handover", new("Asking you to take over the screen", "Asked you to take over the screen", "have you take over the screen")),
        ("computer.ask_secret", new(
            "Asking for a value to type on the screen",
            "Asked for a value to type on the screen",
            "have you type a value on the screen")),
        ("crew.list", new("Listing its bots", "Listed its bots", "look over its crew")),
        ("crew.add", new("Making a bot", "Made a bot", "make a bot")),
        ("crew.change", new("Changing a bot", "Changed a bot", "change a bot")),
        ("crew.remove", new("Removing a bot", "Removed a bot", "remove a bot")),
        ("conversation.show", new("Showing a card", "Showed a card", "show a card")),
        ("time.now", new("Checking the time", "Checked the time", "check the time")),
        ("memory.save", new("Saving a note", "Saved a note", "save a note")),
        ("memory.change", new("Changing a note", "Changed a note", "change a note")),
        ("memory.forget", new("Removing a note", "Removed a note", "remove a note")),
        ("memory.list", new("Reading its notes", "Read its notes", "read its notes")),
        ("delegate", new("Handing work over", "Handed work over", "hand work to a bot beneath it")),
        ("message_bot", new("Messaging a bot", "Messaged a bot", "message another bot")),
        ("phone.call", new("Placing a phone call", "Placed a phone call", "place a phone call")),
        ("phone.guide", new("Guiding a cellular call", "Guided a cellular call", "guide a cellular call")),
        ("phone.status", new("Checking a phone call", "Checked a phone call", "check a phone call")),
        ("phone.transcript", new("Reading a call transcript", "Read a call transcript", "read a call transcript")));

    // The tools of a person's own screen. One card asks for them all, once in a conversation, so they ask in the same
    // words; a call that runs goes by the title its definition gives, like any tool with no words here.
    private static readonly string[] screenTools =
        ["local.windows", "local.look", "local.click", "local.type", "local.key", "local.scroll", "local.open", "local.clipboard_read", "local.clipboard_write", "local.notifications"];

    #endregion

    #region Constants

    private const string ScreenAsk = "use your screen";

    #endregion

    #region Public Methods

    /// <summary>
    /// The card for a call. <paramref name="result"/> is the call's stored result part, when the thread has it: its
    /// whole result, where the call's events hold only the start of it.
    /// </summary>
    public static ToolCard ToCard(this ToolCallView call, PartView? result = null)
    {
        if (cards.TryGetValue(call, out var cached) && Equals(cached.Result, result))
        {
            return cached.Card;
        }

        var card = BuildCard(call, result);
        cards.AddOrUpdate(call, new CachedCard(result, card));
        return card;
    }

    /// <summary>
    /// The call as the stored messages tell it, for a call whose events this screen does not have: it ended as its
    /// result says, or has not started when there is no result yet.
    /// </summary>
    public static ToolCallView FromParts(PartView call, PartView? result)
    {
        if (partCalls.TryGetValue(call, out var cached) && Equals(cached.Result, result))
        {
            return cached.View;
        }

        var built = new ToolCallView(
            call.ToolCallId ?? Guid.Empty,
            call.ToolName ?? string.Empty,
            call.ToolName ?? string.Empty,
            call.Arguments ?? "{}",
            "allow",
            result is null ? "requested" : result.IsError ? "failed" : "completed",
            result?.IsError ?? false);
        partCalls.AddOrUpdate(call, new CachedCall(result, built));
        return built;
    }

    #endregion

    #region Cards

    private static ToolCard BuildCard(ToolCallView call, PartView? result)
    {
        var phase = PhaseOf(call);
        var words = WordsFor(call);
        var (arguments, argumentsText) = ArgumentsOf(call.Arguments);
        var toolName = Canonical(call.ToolName);
        var summary = Summarize(toolName, arguments);

        // A stored result is JSON. The preview in the call's events is the start of it, which may be cut off.
        // Both are read as they came; only what is shown of a structured result is laid out indented.
        var resultText = result?.Result is { Length: > 0 } stored ? stored : call.Preview;

        var outcome = ObjectIn(resultText);
        var commandError = (phase is ToolPhase.Failed || toolName is "sandbox.run" or "local.run")
            && outcome is { } value ? ToolResults.StringOf(value, "error") : null;
        var label = LabelFor(words, phase);
        if (toolName == "local.browser")
        {
            var browser = call.Details?.FirstOrDefault(detail => detail.Name == ToolApprovalRequested.ComputerDetail)?.Text
                ?? (outcome is { } source ? ToolResults.StringOf(source, "computer") : null)
                ?? ToolResults.StringOf(arguments, "computer");
            if (!string.IsNullOrWhiteSpace(browser) && !Guid.TryParse(browser, out _))
            {
                label = $"{label} · {OneLine(browser)}";
            }
        }
        var exitCode = ExitCodeIn(resultText);

        if (phase is ToolPhase.Done && toolName is "sandbox.run" or "local.run"
            && (exitCode is not (null or 0) || !string.IsNullOrWhiteSpace(commandError)))
        {
            phase = ToolPhase.Failed;
        }

        // The result is shown decoded: as JSON, the tabs and line breaks inside its strings would read as escapes.
        var shown = ToolResults.Shown(toolName, resultText, arguments);
        var card = new ToolCard(
            call.ToolCallId,
            phase,
            label,
            words.Ask,
            summary,
            argumentsText,
            CoversAll(arguments, summary),
            shown?.Text,
            exitCode,
            call.Pieces.Count == 0 && toolName is "sandbox.run" or "local.run" ? ToolResults.CommandOutput(resultText) : call.Pieces)
        {
            HasScreenPreview = phase is ToolPhase.Done && toolName is "local.browser" or "local.look" or "computer.screenshot"
                && outcome is { } data && ToolResults.StringOf(data, toolName == "computer.screenshot" ? "screenshot" : "picture") is "attached" or "described",
            ResultLanguage = shown?.Language,
            ResultLength = resultText.Length,
            CommandError = commandError,
            Tool = toolName,
            DurationMs = call.DurationMs,
            ApprovedByPerson = call.ApprovedByPerson,
            Facts = FactsOf(toolName, arguments, resultText, call.Details),
            Takeover = TakeoverOf(call, arguments, resultText),
            SecretInput = SecretInputOf(call, arguments, resultText),
            Card = phase is ToolPhase.Done && !call.IsError && result?.IsError is not true && toolName == "conversation.show"
                ? CardOf(resultText)
                : null,
        };

        return phase is ToolPhase.Done ? card.AsNote(toolName, arguments, resultText) : card;
    }

    private static CardSpec? CardOf(string result)
    {
        if (ObjectIn(result) is not { } value || !value.TryGetProperty("kind", out _))
        {
            return null;
        }

        try
        {
            return value.Deserialize<CardSpec>(cardJson);
        }
#pragma warning disable DRV0005 // A preview is optional. The stored result is read again when it arrives.
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Takeover

    /// <summary>
    /// A request for a person at the screen, while it waits and once the person answered it. Anything else that ended
    /// it (the run was stopped, a restart cut it off) is told by the plain tool card, which says so in its own words.
    /// </summary>
    private static Takeover? TakeoverOf(ToolCallView call, JsonElement arguments, string result)
    {
        if (Canonical(call.ToolName) is not "computer.handover")
        {
            return null;
        }

        TakeoverPhase? phase = call.State switch
        {
            "requested" or "awaiting_approval" => TakeoverPhase.Asked,
            "approved" or "running" => TakeoverPhase.Done,
            "completed" when IsDone(result) => TakeoverPhase.Done,
            // Only the person's answer denies it; its result arrives after the answer's event, which says so already.
            "denied" when result.Length == 0 || IsCouldNot(result) => TakeoverPhase.CouldNot,
            _ => null,
        };
        var reason = arguments.ValueKind is JsonValueKind.Object ? Text(arguments, "reason") : string.Empty;
        return phase is { } known ? new Takeover(call.ToolCallId, reason, known) : null;
    }

    // The person's "I could not do it" is the call's result, whole or as the start of it; any other refusal is an error.
    private static bool IsCouldNot(string result) => NotDone().IsMatch(result);

    // "I'm done" lets the call run, and its result says so. A result that does not is a refusal or a failure.
    private static bool IsDone(string result) => DoneResult().IsMatch(result);

    private static SecretInput? SecretInputOf(ToolCallView call, JsonElement arguments, string result)
    {
        if (Canonical(call.ToolName) is not "computer.ask_secret")
        {
            return null;
        }

        SecretInputPhase? phase = call.State switch
        {
            "requested" or "awaiting_approval" => SecretInputPhase.Asked,
            "completed" when ObjectIn(result) is { } completed
                && completed.TryGetProperty("typed", out var typed)
                && typed.ValueKind is JsonValueKind.True or JsonValueKind.False
                => typed.GetBoolean() ? SecretInputPhase.Typed : SecretInputPhase.NotTyped,
            "denied" => SecretInputPhase.NotTyped,
            _ => null,
        };
        if (phase is null || arguments.ValueKind is not JsonValueKind.Object)
        {
            return null;
        }

        return new SecretInput(
            call.ToolCallId,
            Text(arguments, "label"),
            Integer(arguments, "x") ?? 0,
            Integer(arguments, "y") ?? 0,
            arguments.TryGetProperty("submit", out var submit) && submit.ValueKind is JsonValueKind.True,
            phase.Value);
    }

    #endregion

    #region Words

    private static ToolPhase PhaseOf(ToolCallView call) => call.State switch
    {
        "requested" => ToolPhase.Starting,
        "awaiting_approval" => ToolPhase.WaitingForYou,
        "approved" => ToolPhase.Approved,
        "running" => ToolPhase.Running,
        "completed" => ToolPhase.Done,
        "failed" => ToolPhase.Failed,
        "denied" => ToolPhase.Denied,
        "refused" => ToolPhase.NotAllowed,
        "interrupted" => ToolPhase.Interrupted,
        "cancelled" => ToolPhase.Stopped,
        _ => call.IsError ? ToolPhase.Failed : ToolPhase.Done,
    };

    private static string LabelFor(ToolWords words, ToolPhase phase) => phase switch
    {
        ToolPhase.Starting or ToolPhase.Approved or ToolPhase.Running => words.Doing,
        ToolPhase.WaitingForYou or ToolPhase.Denied or ToolPhase.NotAllowed => Capitalized(words.Ask),
        _ => words.Done,
    };

    private static ToolWords WordsFor(ToolCallView call)
    {
        if (builtIn.TryGetValue(call.ToolName, out var words))
        {
            return words;
        }

        var name = string.IsNullOrWhiteSpace(call.Title) ? call.ToolName : call.Title.Trim();
        return new(name, name, screenTools.Contains(Canonical(call.ToolName)) ? ScreenAsk : $"use {name}");
    }

    private static string Capitalized(string words) =>
        words.Length == 0 ? words : $"{char.ToUpperInvariant(words[0])}{words[1..]}";

    // A model sees a tool's name with its dots as underscores, and a stored call part keeps that spelling.
    private static string Canonical(string toolName) =>
        builtIn.Keys.Concat(screenTools).FirstOrDefault(name => name.Replace('.', '_') == toolName) ?? toolName;

    private static Dictionary<string, ToolWords> Known(params (string Name, ToolWords Words)[] tools)
    {
        var known = tools.ToDictionary(tool => tool.Name, tool => tool.Words, StringComparer.Ordinal);

        foreach (var (name, words) in tools)
        {
            known[name.Replace('.', '_')] = words;
        }

        return known;
    }

    #endregion

    #region Notes

    // A bot's note, once kept, changed, or removed, reads as the note itself, so nothing has to be opened to know
    // what the bot remembers. The words come from the result, which holds the note as it was kept.
    private static ToolCard AsNote(this ToolCard card, string toolName, JsonElement arguments, string result)
    {
        if (!toolName.StartsWith("memory.", StringComparison.Ordinal))
        {
            return card;
        }

        var kept = ObjectIn(result);
        var note = kept is { } found && found.TryGetProperty("note", out var saved) && saved.ValueKind is JsonValueKind.Object ? saved : (JsonElement?)null;
        var text = (note is { } written ? Text(written, "text") : string.Empty) is { Length: > 0 } stored ? stored : Text(arguments, "text");

        return toolName switch
        {
            "memory.save" when text.Length > 0 => card with
            {
                Label = MemoryWords.Remembered(text),
                Summary = string.Empty,
                NoteId = note is { } keptNote && Guid.TryParse(Text(keptNote, "id"), out var noteId) ? noteId : null,
                NoteText = text,
            },
            "memory.change" when text.Length > 0 => card with
            {
                Label = MemoryWords.Updated,
                Summary = string.Empty,
                Facts = [.. new ToolFact[] { new("Before", kept is { } before ? Text(before, "before") : string.Empty), new("After", text) }
                    .Where(fact => fact.Value.Length > 0)],
            },
            "memory.forget" when kept is { } forgot && Text(forgot, "text") is { Length: > 0 } forgotten => card with
            {
                Label = MemoryWords.Forgot(forgotten),
                Summary = string.Empty,
            },
            _ => card,
        };
    }

    // A result's start, as a call's events carry it, can be cut off: it is no whole object yet. A result that is not a
    // JSON object, such as plain text, holds no note and no command outcome.
    private static JsonElement? ObjectIn(string result) =>
        ToolResults.Read(result) is { Form: ResultForm.Whole, Value.ValueKind: JsonValueKind.Object } read ? read.Value : null;

    #endregion

    #region Arguments And Result

    private static string Summarize(string toolName, JsonElement values)
    {
        if (values.ValueKind is not JsonValueKind.Object)
        {
            return OneLine(values.GetRawText());
        }

        return toolName switch
        {
            "sandbox.run" => OneLine(Text(values, "command")),
            "sandbox.read_file" or "sandbox.write_file" or "sandbox.list_files" or "sandbox.share_file" => Text(values, "path"),
            "computer.screenshot" => string.Empty,
            "computer.click" => $"{Text(values, "x")}, {Text(values, "y")}",
            "computer.type" => OneLine(Text(values, "text")),
            "computer.key" => values.TryGetProperty("keys", out var keys) && keys.ValueKind is JsonValueKind.Array
                ? string.Join("+", keys.EnumerateArray().Select(key => key.ToString()))
                : string.Empty,
            "computer.scroll" => $"{Text(values, "direction")} {Text(values, "amount")}".Trim(),
            "crew.add" => NameAndPurpose(values),
            "phone.call" => Text(values, "phone_number"),
            "local.run" => OneLine(Text(values, "command")),
            "local.read_file" or "local.write_file" or "local.list_files" => Text(values, "path"),
            "local.browser" => OneLine(Text(values, "action")),
            "local.agent" => OneLine(Text(values, "prompt")),
            "local.pilot" => OneLine(Text(values, "goal")),
            _ => Generic(values),
        };
    }

    // Every detail of a bot a bot asks to make or remove, each under its own name, so one look decides it.
    // What the arguments do not hold (the model a new bot will use, the bot it goes beneath) the server adds.
    private static IReadOnlyList<ToolFact> FactsOf(
        string toolName,
        JsonElement values,
        string result,
        IReadOnlyList<ToolApprovalDetail>? details)
    {
        string Detail(string name) => details?.FirstOrDefault(detail => detail.Name == name)?.Text ?? string.Empty;
        var answered = ObjectIn(result);

        if (values.ValueKind is not JsonValueKind.Object)
        {
            return [];
        }

        var facts = toolName switch
        {
            "crew.add" =>
            [
                ("Name", Text(values, "name")),
                ("What it is for", Text(values, "description")),
                ("Instructions", Text(values, "instructions")),
                ("Model", Detail(ToolApprovalRequested.ModelDetail)),
                ("Tools", Detail(ToolApprovalRequested.ToolsDetail)),
                ("Works beneath", Detail(ToolApprovalRequested.BeneathDetail)),
            ],
            "crew.change" =>
            [
                ("Bot", Detail(ToolApprovalRequested.BotDetail)),
                ("Name", Text(values, "name")),
                ("What it is for", Text(values, "description")),
                ("Instructions", Text(values, "instructions")),
                ("Model", Detail(ToolApprovalRequested.ModelDetail)),
                ("Tools", Detail(ToolApprovalRequested.ToolsDetail)),
                ("Status", Text(values, "status")),
            ],
            "crew.remove" =>
            [
                ("The bots beneath it", Text(values, "beneath") switch
                {
                    "remove" => "Removed too",
                    "keep" => "Kept, and moved up",
                    _ => string.Empty,
                }),
            ],
            "phone.call" => PhoneFacts(values, answered, details),
            "local.browser" => [("Browser", Detail(ToolApprovalRequested.ComputerDetail))],
            "local.run" or "local.read_file" or "local.write_file" or "local.list_files" or "local.agent" =>
            [
                ("Computer", Detail(ToolApprovalRequested.ComputerDetail)),
                ("What this allows", Detail(ToolApprovalRequested.ConsentDetail)),
            ],
            "local.windows" or "local.look" or "local.click" or "local.type" or "local.key" or "local.scroll" or "local.open" or "local.clipboard_read" or "local.clipboard_write" or "local.notifications"
                or "local.pilot" =>
            [
                ("What this allows", Detail(ToolApprovalRequested.ConsentDetail)),
            ],
            _ => [],
        };

        return [.. facts.Where(fact => fact.Value.Trim().Length > 0).Select(fact => new ToolFact(fact.Name, fact.Value.Trim()))];
    }

    // The new bot as a person would say it: its name, then what it is for.
    private static string NameAndPurpose(JsonElement values) =>
        (Text(values, "name"), OneLine(Text(values, "description"))) switch
        {
            (var name, "") => name,
            ("", var purpose) => purpose,
            (var name, var purpose) => $"{name}: {purpose}",
        };

    private static (string Name, string Value)[] PhoneFacts(
        JsonElement values,
        JsonElement? result,
        IReadOnlyList<ToolApprovalDetail>? details)
    {
        string Detail(string name) => details?.FirstOrDefault(detail => detail.Name == name)?.Text ?? string.Empty;
        string Answer(string name) => result is { } objectValue ? Text(objectValue, name) : string.Empty;
        var givenDuration = Text(values, "max_duration_minutes");
        var calledDuration = Answer("max_duration_minutes");
        var duration = Detail("max_duration_minutes");
        var provider = Detail("provider");

        return
        [
            ("Number", Text(values, "phone_number")),
            ("Task", Text(values, "task")),
            ("First sentence", Detail("first_sentence") is { Length: > 0 } first
                ? first
                : Text(values, "first_sentence")),
            ("Voice", Detail("voice") is { Length: > 0 } voice ? voice : Text(values, "voice")),
            ("Duration", duration.Length > 0
                ? duration
                : Minutes(calledDuration.Length > 0 ? calledDuration : givenDuration)),
            ("Provider", provider.Length > 0
                ? provider
                : Answer("provider_display_name") is { Length: > 0 } displayName
                    ? displayName
                    : Answer("provider")),
        ];
    }

    private static string Minutes(string value) =>
        int.TryParse(value, NumberStyles.Integer, CultureInfo.InvariantCulture, out var minutes)
            ? minutes == 1 ? "1 minute" : $"{minutes} minutes"
            : value;

    // One text value says it all; anything else is the arguments as written, on one line.
    private static string Generic(JsonElement values) =>
        values.EnumerateObject().ToList() switch
        {
            [] => string.Empty,
            [{ Value.ValueKind: JsonValueKind.String } only] => OneLine(ToolResults.StringOf(only.Value) ?? string.Empty),
            _ => OneLine(values.GetRawText()),
        };

    private static bool CoversAll(JsonElement values, string summary) =>
        values.ValueKind is not JsonValueKind.Object
        || values.EnumerateObject().Count() switch
        {
            0 => true,
            1 => summary.Length > 0,
            _ => false,
        };

    private static string Text(JsonElement values, string name) =>
        values.TryGetProperty(name, out var value)
            ? value.ValueKind is JsonValueKind.String ? ToolResults.StringOf(value) ?? string.Empty : value.GetRawText()
            : string.Empty;

    private static int? Integer(JsonElement values, string name) =>
        values.TryGetProperty(name, out var value)
            && value.ValueKind is JsonValueKind.Number
            && value.TryGetInt32(out var number)
                ? number
                : null;

    private static string OneLine(string text) => WhiteSpace().Replace(text, " ").Trim();

    // Arguments are stored as JSON, and shown indented. Arguments that cannot be read within the display budget, or hold
    // an escape the platform will not write out again, are shown as they were stored, and read as none, so the card
    // still shows.
    private static (JsonElement Values, string Shown) ArgumentsOf(string arguments) =>
        ToolResults.Read(arguments) is { Form: ResultForm.Whole } read
            ? (read.Value, ToolResults.HasHalfSurrogate(arguments) ? arguments : Pretty(read.Value))
            : (JsonElement.Parse("{}"), arguments);

    private static string Pretty(JsonElement value) => JsonSerializer.Serialize(value, indented);

    private static int? ExitCodeIn(string result) =>
        ExitCode().Match(result) is { Success: true } found
        && int.TryParse(found.Groups[1].Value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var code)
            ? code
            : null;

    [GeneratedRegex(@"\s+")]
    private static partial Regex WhiteSpace();

    [GeneratedRegex("\"exit_code\"\\s*:\\s*(-?\\d+)")]
    private static partial Regex ExitCode();

    [GeneratedRegex("^\\s*\\{\\s*\"done\"\\s*:\\s*false\\b")]
    private static partial Regex NotDone();

    [GeneratedRegex("^\\s*\\{\\s*\"done\"\\s*:\\s*true\\b")]
    private static partial Regex DoneResult();

    #endregion

    #region Nested Types

    /// <summary>A tool in words: while it works, once it has, and what it asks to do.</summary>
    private sealed record ToolWords(string Doing, string Done, string Ask);

    private sealed record CachedCard(PartView? Result, ToolCard Card);

    private sealed record CachedCall(PartView? Result, ToolCallView View);

    #endregion
}
