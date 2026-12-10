namespace Drover.Ui.Bots;

/// <summary>One choice in the rule builder: the word the server knows it by, and the words a person reads.</summary>
public sealed record RuleChoice(string Value, string Label);

/// <summary>
/// Rules in words. A rule is built as "when, if, then" and read back as one sentence; this is where the builder's
/// choices and that sentence come from, so the screen and a screen reader say the same thing.
/// </summary>
public static class RuleWords
{
    #region Private Fields

    private static readonly RuleChoice[] checkpoints =
    [
        new(BeforeTool, "A tool is about to run"),
        new(AfterTool, "A tool has answered"),
        new(BeforeReply, "The bot is about to reply"),
        new(MessageArrives, "A message arrives"),
    ];

    private static readonly RuleChoice[] toolKinds = [new("read", "reads"), new("write", "writes"), new("critical", "is critical")];

    private static readonly RuleChoice[] builtins = [new("email_address", "an email address"), new("card_number", "a card number"), new("key", "a key or token")];

    private static readonly RuleChoice[] counters = [new("tool_calls", "tool calls"), new("tokens", "tokens")];

    private static readonly RuleChoice[] weekdays =
    [
        new("monday", "Monday"),
        new("tuesday", "Tuesday"),
        new("wednesday", "Wednesday"),
        new("thursday", "Thursday"),
        new("friday", "Friday"),
        new("saturday", "Saturday"),
        new("sunday", "Sunday"),
    ];

    #endregion

    #region Properties

    /// <summary>The mark of a condition that looks for something in text, wherever such a condition is named.</summary>
    public const string CommonForms = "(catches common forms)";

    /// <summary>What a condition on text does not find, said where a person writes one.</summary>
    public static string NotCaught =>
        "Lookalike letters and text split across inputs can escape a match.";

    /// <summary>What the built-in kinds find and do not, said where a person chooses one.</summary>
    public static string NotCaughtHeld =>
        "Card matching looks for plain digits or groups separated by spaces or hyphens. Similar numbers can match.";

    /// <summary>What the address list finds and does not.</summary>
    public static string NotCaughtAddresses =>
        "Checks for @ anywhere in the input, including links. Use named inputs to check recipients exactly.";

    /// <summary>What makes a list on named inputs exact, and what it needs.</summary>
    public static string ListIsExact =>
        "Name the tools and every recipient input. Missing or unlisted values match this rule.";

    /// <summary>The first thing the section says: what a rule is, and which conditions are which.</summary>
    public static string Intro =>
        "Rules apply to chats and routines. Text matches catch common forms.";

    public static IReadOnlyList<RuleChoice> Checkpoints => checkpoints;

    public static IReadOnlyList<RuleChoice> ToolKinds => toolKinds;

    public static IReadOnlyList<RuleChoice> Builtins => builtins;

    public static IReadOnlyList<RuleChoice> Counters => counters;

    public static IReadOnlyList<RuleChoice> Weekdays => weekdays;

    #endregion

    #region Public Methods

    /// <summary>What a rule can do at a checkpoint. Asking exists only before a tool; a person's message is never rewritten.</summary>
    public static IReadOnlyList<RuleChoice> Effects(string checkpoint) =>
    [
        .. checkpoint is BeforeTool ? [new RuleChoice("ask", "Ask a person first")] : Array.Empty<RuleChoice>(),
        new("block", Capitalized(Then(checkpoint, "block"))),
        .. checkpoint is MessageArrives ? [] : new[] { new RuleChoice("redact", "Remove what matched") },
        new("stop", "Stop the run"),
    ];

    /// <summary>Said in the section when the server does not run patterns a person writes.</summary>
    public static string WrittenPatternsOff =>
        "Custom patterns are off. Use contains or a built-in match.";

    /// <summary>
    /// The conditions that mean something at a checkpoint. A pattern a person writes is offered only where the
    /// server runs them.
    /// </summary>
    public static IReadOnlyList<RuleChoice> Conditions(string checkpoint, bool writtenPatterns = true) =>
    [
        .. checkpoint is BeforeTool or AfterTool
            ? [new RuleChoice("tool_is", "The tool is one of"), new RuleChoice("tool_kind", "The tool is of a kind")]
            : Array.Empty<RuleChoice>(),
        new("text_contains", $"{Capitalized(Subject(checkpoint))} contains {CommonForms}"),
        new("text_holds", $"{Capitalized(Subject(checkpoint))} holds {CommonForms}"),
        .. writtenPatterns ? [new RuleChoice("text_matches", $"{Capitalized(Subject(checkpoint))} matches a pattern {CommonForms}")] : Array.Empty<RuleChoice>(),
        .. checkpoint is BeforeTool
            ? [new RuleChoice("not_in_list", "An input is not on a list"), new RuleChoice(AddressesNotInList, $"An email address is not on a list {CommonForms}")]
            : Array.Empty<RuleChoice>(),
        new("time_is", "The time is between"),
        new("run_exceeds", "The run has used more than"),
    ];

    /// <summary>The moments a sentence rule can use. A sentence is checked before a tool or before a reply.</summary>
    public static IReadOnlyList<RuleChoice> SentenceWhen { get; } =
    [
        new(BeforeReply, "Before the bot replies"),
        new(BeforeTool, "Before the bot uses a tool"),
    ];

    /// <summary>What a sentence rule can do. A reply cannot ask a person first.</summary>
    public static IReadOnlyList<RuleChoice> SentenceThen(string checkpoint) =>
        checkpoint == BeforeReply
            ? [new RuleChoice("block", "Hold the bot to it"), new("stop", "Stop the run")]
            : [new RuleChoice("ask", "Ask me"), new("block", "Hold the bot to it"), new("stop", "Stop the run")];

    /// <summary>Which tools a sentence rule about a tool covers, in the order of the alphabet. Tools that change something is filled in.</summary>
    public static IReadOnlyList<RuleChoice> SentenceApplies { get; } =
    [
        new(AppliesChosen, "Chosen tools"),
        new(AppliesEvery, "Every tool"),
        new(AppliesChanging, "Tools that change something"),
    ];

    /// <summary>The whole rule as one sentence: "When a tool is about to run, if the tool writes, then ask a person first."</summary>
    public static string Sentence(string checkpoint, string effect, IReadOnlyList<RuleConditionBody> conditions)
    {
        if (conditions.FirstOrDefault(condition => condition.Kind == "judged") is { } judged)
        {
            return JudgedSentence(checkpoint, effect, conditions, judged);
        }

        var when = (checkpoints.FirstOrDefault(choice => choice.Value == checkpoint)?.Label ?? checkpoint).ToLowerInvariant();
        var holds = string.Join(" and ", conditions.Select(condition => IsPattern(condition) ? $"{Condition(checkpoint, condition)} {CommonForms}" : Condition(checkpoint, condition)));
        return conditions.Count == 0 ? $"When {when}, {Then(checkpoint, effect)}." : $"When {when}, if {holds}, then {Then(checkpoint, effect)}.";
    }

    public static string Sentence(BotRuleResponse rule) => Sentence(rule.Checkpoint, rule.Effect, rule.Conditions);

    /// <summary>The section's one line while it is closed: "No rules", or how many and how many of them are off.</summary>
    public static string Summary(IReadOnlyList<BotRuleResponse>? rules)
    {
        if (rules is null)
        {
            return "Loading";
        }

        if (rules.Count == 0)
        {
            return "No rules";
        }

        var off = rules.Count(rule => !rule.Enabled || rule.OffHere);
        var count = rules.Count == 1 ? "1 rule" : $"{rules.Count} rules";
        return off == 0 ? count : $"{count}, {off} off";
    }

    /// <summary>What a trial found, as a sentence. The server decided; this only words it.</summary>
    public static string Trial(TryRulesResponse found)
    {
        const string Tried = "Some of the rules tried look for something in text: they catch common forms";

        if (found.Judgment is { } judgment)
        {
            return JudgedTrial(judgment, found.Probability);
        }

        if (found.Effect is null || found.RuleName is null)
        {
            return found.CatchesCommonForms ? $"No rule applies to this sample. {Tried}, so this is not proof that nothing is there." : "No rule applies to this sample.";
        }

        var answer = $"The rule \"{found.RuleName}\" would {Would(found.Effect)}: {found.Why}.";
        return found.CatchesCommonForms ? $"{answer} {Tried} and are not a guarantee." : answer;
    }

    /// <summary>
    /// Whether a condition looks for something in text. Such a condition catches the common forms and is not a
    /// guarantee; every other condition is exact. A list is exact when it names its inputs.
    /// </summary>
    public static bool IsPattern(RuleConditionBody condition) =>
        condition.Kind is "text_contains" or "text_holds" or "text_matches" || (condition.Kind is "not_in_list" && string.IsNullOrWhiteSpace(condition.Argument));

    #endregion

    #region Private Methods

    private static string JudgedSentence(string checkpoint, string effect, IReadOnlyList<RuleConditionBody> conditions, RuleConditionBody judged)
    {
        var then = effect switch
        {
            "ask" => "Asks you.",
            "stop" => "Stops the run.",
            _ => "Holds the bot to it.",
        };
        return $"{JudgedWhen(checkpoint, conditions)}: \"{judged.Statement?.Trim()}\" {then} (judged, not guaranteed)";
    }

    private static string JudgedWhen(string checkpoint, IReadOnlyList<RuleConditionBody> conditions)
    {
        if (checkpoint == BeforeReply)
        {
            return "Before the bot replies";
        }

        if (conditions.FirstOrDefault(condition => condition.Kind == "tool_is") is { } tools)
        {
            var names = tools.Tools ?? [];
            return names.Count == 0 ? "Before the chosen tools" : $"Before {string.Join(" or ", names)}";
        }

        var kinds = conditions.FirstOrDefault(condition => condition.Kind == "tool_kind")?.ToolKinds ?? [];

        if (kinds.Count == 0)
        {
            return "Before any tool";
        }

        var changes = kinds.Count == 2 && kinds.Contains("write") && kinds.Contains("critical");
        return changes
            ? "Before a tool that changes something"
            : $"Before a tool that {string.Join(" or ", kinds.Select(kind => Label(toolKinds, kind)))}";
    }

    private static string JudgedTrial(string judgment, double? probability)
    {
        var percent = probability is { } value
            ? $" ({Percent(judgment == "passes" ? 1 - value : value)})"
            : string.Empty;
        return judgment switch
        {
            "applies" => $"The rule applies{percent}.",
            "passes" => $"The rule does not apply{percent}.",
            _ => $"The check was uncertain{percent}, so it would ask a person.",
        };
    }

    private static string Percent(double probability) =>
        $"{Math.Round(Math.Clamp(probability, 0, 1) * 100, MidpointRounding.AwayFromZero).ToString(CultureInfo.InvariantCulture)}%";

    private static string Subject(string checkpoint) => checkpoint switch
    {
        BeforeTool => "the tool's input",
        AfterTool => "the tool's answer",
        BeforeReply => "the reply",
        _ => "the message",
    };

    private static string Then(string checkpoint, string effect) => effect switch
    {
        "redact" => "remove what matched",
        "ask" => "ask a person first",
        "stop" => "stop the run",
        _ => checkpoint switch
        {
            BeforeTool => "do not run it",
            AfterTool => "keep the answer from the bot",
            BeforeReply => "do not send it",
            _ => "do not give it to the bot",
        },
    };

    private static string Would(string effect) => effect switch
    {
        "redact" => "remove what matched",
        "ask" => "ask a person first",
        "stop" => "stop the run",
        _ => "block this",
    };

    private static string Condition(string checkpoint, RuleConditionBody condition)
    {
        var subject = string.IsNullOrWhiteSpace(condition.Argument) ? Subject(checkpoint) : $"the input \"{condition.Argument}\"";
        return condition.Kind switch
        {
            "tool_is" => $"the tool is {Either(condition.Tools ?? [])}",
            "tool_kind" => $"the tool {Either([.. (condition.ToolKinds ?? []).Select(kind => Label(toolKinds, kind))])}",
            "text_contains" => $"{subject} contains {Either([.. (condition.Entries ?? []).Select(entry => $"\"{entry}\"")])}",
            "text_holds" => $"{subject} holds {Label(builtins, condition.Builtin)}",
            "text_matches" => $"{subject} matches the pattern {condition.Pattern}",
            "not_in_list" => $"{Inputs(condition.Argument)} not one of {string.Join(", ", condition.Entries ?? [])}",
            "time_is" => Time(condition),
            "run_exceeds" => $"the run has used more than {condition.Limit?.ToString("N0", CultureInfo.InvariantCulture)} {Label(counters, condition.Counter)}",
            _ => condition.Kind ?? string.Empty,
        };
    }

    // A list rule names one input or several, parted by commas.
    private static string Inputs(string? argument)
    {
        string[] names = [.. (argument ?? string.Empty).Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries).Select(name => $"\"{name}\"")];
        return names.Length switch
        {
            0 => "an email address anywhere in the tool's input is",
            1 => $"the input {names[0]} is",
            _ => $"any of the inputs {string.Join(", ", names)} is",
        };
    }

    private static string Time(RuleConditionBody condition)
    {
        var days = condition.Weekdays is { Count: > 0 } named ? $" on {string.Join(", ", named.Select(day => Label(weekdays, day)))}" : string.Empty;
        return $"it is between {condition.From} and {condition.To}{days} ({condition.TimeZone})";
    }

    // A condition still being written has nothing chosen yet; the sentence shows the gap.
    private static string Either(IReadOnlyList<string> words) => words.Count == 0 ? "…" : string.Join(" or ", words);

    private static string Label(IReadOnlyList<RuleChoice> choices, string? value) =>
        choices.FirstOrDefault(choice => choice.Value == value)?.Label ?? value ?? string.Empty;

    private static string Capitalized(string words) => words.Length == 0 ? words : $"{char.ToUpperInvariant(words[0])}{words[1..]}";

    #endregion

    #region Checkpoints

    /// <summary>The builder's own name for a list with no input named: every email address in the tool's input.</summary>
    public const string AddressesNotInList = "addresses_not_in_list";

    public const string BeforeTool = "before_tool";

    public const string AfterTool = "after_tool";

    public const string BeforeReply = "before_reply";

    public const string MessageArrives = "message_arrives";

    /// <summary>A sentence rule covers tools that write or are critical.</summary>
    public const string AppliesChanging = "changing";

    /// <summary>A sentence rule covers every tool.</summary>
    public const string AppliesEvery = "every";

    /// <summary>A sentence rule covers tools the person names.</summary>
    public const string AppliesChosen = "chosen";

    #endregion
}
