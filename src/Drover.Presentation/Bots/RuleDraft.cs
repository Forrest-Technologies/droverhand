namespace Drover.Ui.Bots;

/// <summary>One condition while a person is writing it. Every field a condition kind can use is here; the kind says which are sent.</summary>
public sealed class ConditionDraft
{
    #region Private Fields

    private const string RecipientInputs = "to, cc, bcc";

    #endregion

    #region Properties

    public string Kind { get; set; } = "text_contains";

    public HashSet<string> Tools { get; } = [];

    public HashSet<string> ToolKinds { get; } = [];

    /// <summary>The inputs a list checks. It starts on the fields a recipient can be in.</summary>
    public string Argument { get; set; } = RecipientInputs;

    /// <summary>The words or list entries, one on each line.</summary>
    public string Entries { get; set; } = string.Empty;

    public string Pattern { get; set; } = string.Empty;

    public string Builtin { get; set; } = "card_number";

    public string From { get; set; } = "22:00";

    public string To { get; set; } = "07:00";

    public HashSet<string> Weekdays { get; } = [];

    public string TimeZone { get; set; } = string.Empty;

    public string Counter { get; set; } = "tool_calls";

    public string Limit { get; set; } = "20";

    /// <summary>The sentence a judged condition checks.</summary>
    public string Statement { get; set; } = string.Empty;

    /// <summary>How sure the check must be, as a percent from 50 to 99. Empty uses the server's usual 80.</summary>
    public string Confidence { get; set; } = "80";

    #endregion

    #region Public Methods

    public static ConditionDraft Of(RuleConditionBody body, string timeZone)
    {
        var draft = new ConditionDraft
        {
            Kind = body.Kind is "not_in_list" && string.IsNullOrWhiteSpace(body.Argument) ? RuleWords.AddressesNotInList : body.Kind ?? "text_contains",
            Argument = body.Argument ?? RecipientInputs,
            Entries = string.Join('\n', body.Entries ?? []),
            Pattern = body.Pattern ?? string.Empty,
            Builtin = body.Builtin ?? "card_number",
            From = body.From ?? "22:00",
            To = body.To ?? "07:00",
            TimeZone = body.TimeZone ?? timeZone,
            Counter = body.Counter ?? "tool_calls",
            Limit = body.Limit?.ToString(CultureInfo.InvariantCulture) ?? "20",
            Statement = body.Statement ?? string.Empty,
            Confidence = body.MinConfidence is { } confidence
                ? Math.Round(confidence * 100, MidpointRounding.AwayFromZero).ToString(CultureInfo.InvariantCulture)
                : "80",
        };
        draft.Tools.UnionWith(body.Tools ?? []);
        draft.ToolKinds.UnionWith(body.ToolKinds ?? []);
        draft.Weekdays.UnionWith(body.Weekdays ?? []);
        return draft;
    }

    /// <summary>The condition as it is sent: only what its kind uses.</summary>
    public RuleConditionBody ToBody()
    {
        string[] entries = [.. Entries.Split('\n', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)];
        return Kind switch
        {
            "tool_is" => new RuleConditionBody(Kind) { Tools = [.. Tools.Order(StringComparer.Ordinal)] },
            "tool_kind" => new RuleConditionBody(Kind) { ToolKinds = [.. RuleWords.ToolKinds.Select(kind => kind.Value).Where(ToolKinds.Contains)] },
            "text_contains" => new RuleConditionBody(Kind) { Entries = entries },
            "text_holds" => new RuleConditionBody(Kind) { Builtin = Builtin },
            "text_matches" => new RuleConditionBody(Kind) { Pattern = Pattern },
            "not_in_list" => new RuleConditionBody(Kind) { Argument = Argument.Trim(), Entries = entries },

            // The server knows this as a list with no input named: every email address anywhere in the tool's input.
            RuleWords.AddressesNotInList => new RuleConditionBody("not_in_list") { Entries = entries },
            "judged" => new RuleConditionBody(Kind) { Statement = Statement.Trim(), MinConfidence = ConfidenceValue(Confidence) },
            "time_is" => new RuleConditionBody(Kind)
            {
                From = Clock(From),
                To = Clock(To),
                Weekdays = Weekdays.Count == 0 ? null : [.. RuleWords.Weekdays.Select(day => day.Value).Where(Weekdays.Contains)],
                TimeZone = TimeZone.Trim(),
            },
            _ => new RuleConditionBody(Kind)
            {
                Counter = Counter,
                Limit = long.TryParse(Limit, NumberStyles.None, CultureInfo.InvariantCulture, out var limit) ? limit : null,
            },
        };
    }

    #endregion

    #region Private Methods

    // A time field gives hours and minutes, and seconds too in some browsers. The server reads HH:mm.
    private static string Clock(string time) => time.Length > 5 ? time[..5] : time;

    // Empty is the server's usual 80. Anything else is a percent the server checks again.
    private static double? ConfidenceValue(string text) =>
        int.TryParse(text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var percent) ? percent / 100d : null;

    #endregion
}

/// <summary>A rule while a person is writing it.</summary>
public sealed class RuleDraft
{
    #region Private Fields

    private const int MaxNameLength = 100;

    #endregion

    #region Properties

    public string Name { get; set; } = string.Empty;

    public bool Enabled { get; set; } = true;

    public string Checkpoint { get; set; } = RuleWords.BeforeTool;

    public string Effect { get; set; } = "ask";

    public List<ConditionDraft> Conditions { get; } = [];

    /// <summary>True when this draft was read from one sentence. Its body is rebuilt from the three choices.</summary>
    private bool SentenceRule { get; set; }

    /// <summary>The sentence, kept apart from the name so a long sentence is not cut down to a name.</summary>
    public string Statement { get; set; } = string.Empty;

    /// <summary>Which tools a sentence about a tool covers: changing, every, or chosen.</summary>
    public string Applies { get; set; } = RuleWords.AppliesChanging;

    /// <summary>How sure, as a percent from 50 to 99. 80 is filled in.</summary>
    public string Confidence { get; set; } = "80";

    /// <summary>The tools a person names when the sentence covers chosen tools.</summary>
    public HashSet<string> ChosenTools { get; } = [];

    #endregion

    #region Public Methods

    public static RuleDraft Of(BotRuleResponse rule, string timeZone)
    {
        var draft = new RuleDraft { Name = rule.Name, Enabled = rule.Enabled, Checkpoint = rule.Checkpoint, Effect = rule.Effect };
        draft.Conditions.AddRange(rule.Conditions.Select(condition => ConditionDraft.Of(condition, timeZone)));
        return draft;
    }

    /// <summary>The preview of a sentence the server read. A reply that would ask is held to the sentence instead.</summary>
    public static RuleDraft FromSentence(BotRuleBody body)
    {
        var judged = body.Conditions?.FirstOrDefault(condition => condition.Kind == "judged");
        var applies = body.Conditions?.Any(condition => condition.Kind == "tool_is") == true
            ? RuleWords.AppliesChosen
            : body.Conditions?.Any(condition => condition.Kind == "tool_kind") == true
                ? RuleWords.AppliesChanging
                : RuleWords.AppliesEvery;
        var draft = new RuleDraft
        {
            SentenceRule = true,
            Name = body.Name ?? string.Empty,
            Enabled = body.Enabled,
            Checkpoint = body.Checkpoint ?? RuleWords.BeforeTool,
            Effect = body.Effect ?? "ask",
            Statement = judged?.Statement ?? string.Empty,
            Applies = applies,
            Confidence = judged?.MinConfidence is { } confidence
                ? Math.Round(confidence * 100, MidpointRounding.AwayFromZero).ToString(CultureInfo.InvariantCulture)
                : "80",
        };

        if (draft.Checkpoint == RuleWords.BeforeReply && draft.Effect == "ask")
        {
            draft.Effect = "block";
        }

        var tools = body.Conditions?.FirstOrDefault(condition => condition.Kind == "tool_is")?.Tools;
        if (tools is not null)
        {
            draft.ChosenTools.UnionWith(tools);
        }

        return draft;
    }

    /// <summary>Empty is allowed: the server uses 80. Any other text has to be a percent from 50 to 99.</summary>
    public static bool ConfidenceHolds(string text) =>
        string.IsNullOrWhiteSpace(text)
        || (int.TryParse(text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var percent) && percent is >= 50 and <= 99);

    public BotRuleBody ToBody() => SentenceRule ? SentenceBody() : new(Name.Trim(), Enabled, Checkpoint, Effect, [.. Conditions.Select(condition => condition.ToBody())]);

    /// <summary>
    /// Moves the rule to another checkpoint and drops what means nothing there: conditions that checkpoint does not
    /// have, and an effect it cannot carry out. A sentence stays at the two moments that can judge one.
    /// </summary>
    public void MoveTo(string checkpoint)
    {
        Checkpoint = checkpoint;
        var allowed = RuleWords.Conditions(checkpoint).Select(choice => choice.Value).ToHashSet(StringComparer.Ordinal);
        var keepsSentence = checkpoint is RuleWords.BeforeTool or RuleWords.BeforeReply;
        Conditions.RemoveAll(condition => condition.Kind == "judged" ? !keepsSentence : !allowed.Contains(condition.Kind));
        var effects = RuleWords.Effects(checkpoint);

        if (effects.All(choice => choice.Value != Effect))
        {
            Effect = effects[0].Value;
        }
    }

    #endregion

    #region Private Methods

    private BotRuleBody SentenceBody()
    {
        List<RuleConditionBody> conditions = [];

        if (Checkpoint == RuleWords.BeforeTool)
        {
            if (Applies == RuleWords.AppliesChosen)
            {
                conditions.Add(new RuleConditionBody("tool_is") { Tools = [.. ChosenTools.Order(StringComparer.Ordinal)] });
            }
            else if (Applies != RuleWords.AppliesEvery)
            {
                conditions.Add(new RuleConditionBody("tool_kind") { ToolKinds = ["write", "critical"] });
            }
        }

        var effect = Checkpoint == RuleWords.BeforeReply && Effect == "ask" ? "block" : Effect;
        conditions.Add(new RuleConditionBody("judged")
        {
            Statement = Statement.Trim(),
            MinConfidence = string.IsNullOrWhiteSpace(Confidence) ? null : ConditionConfidence(),
        });
        var name = string.IsNullOrWhiteSpace(Name) ? Statement.Trim() : Name.Trim();
        if (name.Length > MaxNameLength)
        {
            name = name[..MaxNameLength];
        }

        return new BotRuleBody(name, Enabled, Checkpoint, effect, conditions);
    }

    private double? ConditionConfidence() =>
        int.TryParse(Confidence.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var percent) ? percent / 100d : null;

    #endregion
}

/// <summary>A rule offered ready-made. Choosing one adds it as written; it can be changed like any other afterwards.</summary>
public sealed record RuleStarter(string Label, IReadOnlyList<BotRuleBody> Rules);

/// <summary>The starters the editor offers.</summary>
public static class RuleStarters
{
    #region Public Methods

    /// <summary>
    /// The rules the space's extensions offer, one starter each, named for the extension it comes from. Adding one
    /// goes the way any starter does: the extension itself gives no bot a rule.
    /// </summary>
    public static IReadOnlyList<RuleStarter> From(IReadOnlyList<ExtensionSummary> extensions) =>
    [
        .. extensions.SelectMany(extension => extension.Parts.Rules.Select(rule => new RuleStarter($"{rule.Name} (from {extension.Name})", [rule]))),
    ];

    /// <summary>The starters, with quiet hours in a person's own time zone.</summary>
    public static IReadOnlyList<RuleStarter> For(string timeZone) =>
    [
        new("Ask before anything that writes",
        [
            new BotRuleBody(
                "Ask before anything that writes",
                true,
                RuleWords.BeforeTool,
                "ask",
                [new RuleConditionBody("tool_kind") { ToolKinds = ["write", "critical"] }]),
        ]),
        // These look for something in text, so their names say what they are and promise nothing more.
        new("Block common forms of a card number or key",
        [
            new BotRuleBody("Block a card number (common forms)", true, RuleWords.BeforeTool, "block", [new RuleConditionBody("text_holds") { Builtin = "card_number" }]),
            new BotRuleBody("Block a key (common forms)", true, RuleWords.BeforeTool, "block", [new RuleConditionBody("text_holds") { Builtin = "key" }]),
        ]),
        new("Quiet hours",
        [
            new BotRuleBody(
                "Quiet hours",
                true,
                RuleWords.BeforeTool,
                "block",
                [
                    new RuleConditionBody("tool_kind") { ToolKinds = ["write", "critical"] },
                    new RuleConditionBody("time_is") { From = "22:00", To = "07:00", TimeZone = timeZone },
                ]),
        ]),
    ];

    #endregion
}
