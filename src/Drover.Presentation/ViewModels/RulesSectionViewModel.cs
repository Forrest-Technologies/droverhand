namespace Drover.Presentation.ViewModels;

/// <summary>
/// Rules a person writes as "when, if, then" and the server enforces: a bot's, in the bot editor's Rules section, or
/// the space's rules for all bots, on the Rules screen. The holder says whose they are and carries every change.
/// </summary>
public sealed class RulesSectionViewModel(IRuleHolder holder, SessionState session, ILogger logger)
{
    #region Private Fields

    private const int MaxSentenceLength = 200;

    private IReadOnlyList<RuleStarter> starters = RuleStarters.For(TimeZone);

    private IReadOnlyList<RuleStarter>? offered;

    private IReadOnlyList<RuleStarter> all = [];

    private string tryTool = string.Empty;

    private RuleFocus? focus;

    private string sentence = string.Empty;

    /// <summary>Bumped when the section closes, so a reading that arrives afterwards is dropped.</summary>
    private int sentenceReading;

    #endregion

    #region Properties

    public static string LoadingRules => "Loading the rules.";

    public static string InheritedName => "Rules this bot inherits";

    public static string OwnName => "Rules";

    /// <summary>The title over the rules a person changes here: a bot's own, or the space's for all bots.</summary>
    public string OwnTitle => ForAllBots ? "Rules for all bots" : OwnName;

    public static string SwitchLabel => "On";

    public static string WriteRule => "Write conditions";

    public static string SentenceLabel => "Write a rule";

    public static string AddSentenceLabel => "Add";

    public static string SaveSentence => "Save rule";

    public static string HowSureLabel => "How sure";

    public static string MoreLabel => "More";

    public static string AppliesLabel => "Applies to";

    public static string SentencePlaceholder => "Example: Always ask me before sending an email.";

    public static string SentenceStatementLabel => "Sentence";

    public static string SuggestLabel => "Suggest rules from what I say";

    public static string ConnectModelLine => "To write rules as sentences, connect a decision model.";

    public static string SentenceRulesOffLine => "Rules written as a sentence are turned off on this server.";

    public static string HowSureProblem => "How sure is a percent from 50 to 99.";

    public static string SentenceLineProblem => "Write the rule as one line of up to 200 characters.";

    public static string StartersLegend => "Starters. Each adds a rule you can then change.";

    public static string WhenLabel => "When";

    public static string NoTools => "This bot has no tools yet. Give it one in the Tools section first.";

    public static string ToolsLegend => "Tools";

    public static string ToolKindLegend => "The tool";

    public static string EntriesLabel => "Any of these, one on each line";

    public static string WhatLabel => "What";

    public static string PatternLabel => "Pattern";

    public static string PatternHint => "A regular expression. Lookarounds and backreferences are not accepted.";

    public static string InputNamesLabel => "Input names";

    public static string InputNamesHint => "Parted by commas, such as to, cc, bcc.";

    public static string AllowedLabel => "Allowed, one on each line";

    public static string AllowedHint => "Each value has to be one whole entry, as written. A domain such as example.org allows its addresses and subdomains.";

    public static string AddressesHint => "A domain such as example.org allows its addresses and subdomains.";

    public static string FromLabel => "From";

    public static string ToLabel => "To";

    public static string TimeZoneLabel => "Time zone";

    public static string TimeZoneHint => "An IANA name, such as Europe/Berlin.";

    public static string DaysLegend => "Only on these days. None chosen means every day.";

    public static string MoreThanLabel => "More than";

    public static string OfLabel => "Of";

    public static string ThenLabel => "Then";

    public static string NameLabel => "Name";

    public static string NameHint => "Shown in the run when the rule applies.";

    public static string ReadsAs => "Reads as";

    public static string Cancel => "Cancel";

    public static string TryLegend => "Try it";

    public static string AsIfLabel => "As if";

    public static string ToolLabel => "Tool";

    public static string TryButton => "Try the rules";

    public static string WhatWouldBeLeft => "What would be left";

    /// <summary>
    /// The starters Drover has, then the rules the space's extensions offer. The same list is given back until
    /// either changes, so the screen draws its buttons once.
    /// </summary>
    public IReadOnlyList<RuleStarter> Starters
    {
        get
        {
            if (!ReferenceEquals(offered, holder.ExtensionStarters))
            {
                offered = holder.ExtensionStarters;
                all = [.. starters, .. offered];
            }

            return all;
        }
    }

    public bool Loading => holder.Rules is null;

    public bool WrittenPatterns => holder.WrittenPatterns;

    /// <summary>Owners and admins write rules. Everyone else reads them.</summary>
    public bool CanChange => session.Space?.Role is "owner" or "admin";

    /// <summary>The sentence a person is writing. Nothing is stored until they save the preview.</summary>
    public string Sentence => sentence;

    /// <summary>The preview read from <see cref="Sentence"/>, or null until Add.</summary>
    public RuleDraft? SentenceDraft { get; private set; }

    /// <summary>Set when the decision model could not read the sentence. The preview is still the default.</summary>
    public string? ReadingNote { get; private set; }

    /// <summary>Suggesting rules from what a person says waits until that route exists, so no switch is shown.</summary>
    public bool SuggestShown => false;

    /// <summary>Whether these are the space's rules for all bots, which show a lock and no bot's tools.</summary>
    public bool ForAllBots => holder.ForAllBots;

    /// <summary>The bot editor's opening line. The Rules screen says what these rules are above the panel instead.</summary>
    public bool IntroShown => !ForAllBots;

    public bool SentenceFieldShown => !ForAllBots && CanChange && holder.SentenceRules == SentenceRuleOffer.Available && Draft is null && SentenceDraft is null;

    public bool ConnectModelShown => !ForAllBots && CanChange && holder.SentenceRules == SentenceRuleOffer.NoDecisionModel && Draft is null && SentenceDraft is null;

    public bool SentenceOffShown => !ForAllBots && CanChange && holder.SentenceRules == SentenceRuleOffer.TurnedOff && Draft is null && SentenceDraft is null;

    public string SentencePreview => SentenceDraft is null
        ? string.Empty
        : RuleWords.Sentence(SentenceDraft.Checkpoint, SentenceDraft.Effect, SentenceDraft.ToBody().Conditions!);

    public bool AppliesShown => SentenceDraft?.Checkpoint == RuleWords.BeforeTool;

    public bool ChosenToolsShown => AppliesShown && SentenceDraft!.Applies == RuleWords.AppliesChosen;

    public IReadOnlyList<BotRuleResponse> Inherited => [.. holder.Rules!.Where(rule => rule.Inherited)];

    public IReadOnlyList<BotRuleResponse> Own => [.. holder.Rules!.Where(rule => !rule.Inherited)];

    /// <summary>The rule being written or changed, or null while none is.</summary>
    public RuleDraft? Draft { get; private set; }

    public Guid? EditedId { get; private set; }

    public bool Busy { get; private set; }

    public string? Problem { get; private set; }

    public string? Announcement { get; private set; }

    /// <summary>
    /// Shown on the rules section when the first enabled reply rule is saved. A later save clears it, and so does
    /// closing the section. The same words are also read out.
    /// </summary>
    public string? ReplyNote { get; private set; }

    public string TryCheckpoint { get; set; } = RuleWords.BeforeTool;

    public string TrySample { get; set; } = string.Empty;

    public bool Trying { get; private set; }

    public string? TryProblem { get; private set; }

    public TryRulesResponse? Trial { get; private set; }

    public string FormLegend => EditedId is null ? "New rule" : "Change rule";

    public string SaveLabel => EditedId is null ? "Add rule" : "Save rule";

    public string AddConditionLabel => Draft!.Conditions.Count == 0 ? "Add a condition" : "Add another condition";

    public IReadOnlyList<RuleChoice> Effects => RuleWords.Effects(Draft!.Checkpoint);

    public string Preview => RuleWords.Sentence(Draft!.Checkpoint, Draft.Effect, Draft.ToBody().Conditions!);

    /// <summary>The trial is offered once there is a rule to try, or one being written. A member reads rules and does not try them.</summary>
    public bool TryShown => !ForAllBots && CanChange && (holder.Rules!.Count > 0 || Draft is not null || SentenceDraft is not null);

    public string TryHint =>
        $"The server checks a sample against these rules, the way a run would. Nothing is run or saved.{(SentenceDraft is not null || (Draft is not null && EditedId is null) ? " The rule being written is tried too." : null)}";

    public IReadOnlyList<string> ToolNames => holder.RuleToolNames;

    public bool TryOnTool => TryCheckpoint is RuleWords.BeforeTool or RuleWords.AfterTool;

    public bool TryToolShown => TryOnTool && ToolNames.Count > 0;

    public string? TryTool => ToolNames.Contains(tryTool) ? tryTool : ToolNames is [var first, ..] ? first : null;

    public string TrySampleLabel => TryOnTool ? "Sample, as JSON" : "Sample text";

    public string? TrialWords => Trial is null ? null : RuleWords.Trial(Trial);

    /// <summary>What a trial leaves of the sample, as the machine text it is, or null when it leaves it whole.</summary>
    public string? Left => Trial?.RedactedJson ?? Trial?.RedactedText;

    private static string TimeZone => TimeZoneInfo.Local.HasIanaId ? TimeZoneInfo.Local.Id : "UTC";

    #endregion

    #region Public Methods

    /// <summary>
    /// An inherited rule's name with where it is changed: on the bot above it came from, or on the Rules screen for a rule
    /// for all bots. A rule for all bots switched off for this bot says so.
    /// </summary>
    public static string InheritedLine(BotRuleResponse rule) =>
        rule.AllBots
            ? $"{rule.Name} · for all bots, changed on the Rules screen{(!rule.Enabled ? " · off" : rule.OffHere ? " · off for this bot" : null)}"
            : $"{rule.Name} · from {rule.BotName}, changed there{(rule.Enabled ? null : " · off")}";

    /// <summary>What a rule for all bots says about itself on the Rules screen: whether it is locked, and how many bots it is off for.</summary>
    // The lock has its own switch beside the rule, so only how many bots a rule is off for is said as a badge.
    public static IReadOnlyList<string> SpaceBadges(BotRuleResponse rule) =>
        rule.OffFor.Count switch { 0 => [], 1 => ["Off for 1 bot"], var count => [$"Off for {count} bots"] };

    /// <summary>Whether a person can switch this inherited rule for all bots off for this bot, here.</summary>
    public bool CanSwitchForBot(BotRuleResponse rule) => !ForAllBots && CanChange && rule.AllBots && !rule.Locked && rule.Enabled;

    public static string ForBotSwitchLabel => "On for this bot";

    public static string LockSwitchLabel => "Locked";

    public static string ChangeLabel(BotRuleResponse rule) => $"Change the rule {rule.Name}";

    public static string RemoveLabel(BotRuleResponse rule) => $"Remove the rule {rule.Name}";

    public static string RemovedAnnouncement(BotRuleResponse rule) => $"Rule removed: {rule.Name}.";

    public static string PutBackAnnouncement(BotRuleResponse rule) => $"Rule put back: {rule.Name}.";

    public static string UndoName(BotRuleResponse rule) => $"Undo removing {rule.Name}";

    public static string PutBackFailed(string sentence) => $"The rule could not be put back. {sentence}";

    public static string RepliesWhole(string bot) => $"{bot}'s replies will appear whole, not word by word, while this rule is on.";

    public static string ConditionName(int number) => $"Condition {number}";

    public static string IfLabel(int number) => number == 1 ? "If" : "And if";

    public static string RemoveConditionLabel(int number) => $"Remove condition {number}";

    /// <summary>The kinds a condition may be. A rule that already has a written pattern keeps showing it, so opening the rule does not change it unseen.</summary>
    public IReadOnlyList<RuleChoice> ConditionChoices(ConditionDraft condition)
    {
        // A rule for all bots names no one bot's tools; it can still name a kind of tool.
        var choices = RuleWords.Conditions(Draft!.Checkpoint, WrittenPatterns || condition.Kind is "text_matches")
            .Where(choice => !ForAllBots || choice.Value != "tool_is" || condition.Kind == "tool_is")
            .ToList();
        return condition.Kind == "judged" ? [new RuleChoice("judged", "The sentence"), .. choices] : choices;
    }

    public void TypeSentence(string text) => Change(() => sentence = text);

    public void Add()
    {
        Draft = new RuleDraft();
        Draft.Conditions.Add(new ConditionDraft { Kind = "tool_kind", TimeZone = TimeZone });
        EditedId = null;
        SentenceDraft = null;
        ReadingNote = null;
        Problem = null;
        holder.Notify();
    }

    public async Task AddSentence()
    {
        if (Busy)
        {
            return;
        }

        var text = sentence.Trim();
        if (text.Length == 0 || text.Length > MaxSentenceLength || text.Any(char.IsControl))
        {
            Problem = SentenceLineProblem;
            holder.Notify();
            return;
        }

        var readingId = sentenceReading;
        Busy = true;
        Problem = null;
        holder.Notify();

        try
        {
            var reading = await holder.ReadRuleSentence(text);
            if (readingId != sentenceReading)
            {
                return;
            }

            Draft = null;
            EditedId = null;
            SentenceDraft = RuleDraft.FromSentence(reading.Draft);
            ReadingNote = reading.Note;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (readingId != sentenceReading)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RulesSectionViewModel));
            Problem = Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            if (readingId == sentenceReading)
            {
                Busy = false;
                holder.Notify();
            }
        }
    }

    public void MoveSentenceTo(string checkpoint)
    {
        var draft = SentenceDraft!;
        draft.Checkpoint = checkpoint;

        if (checkpoint == RuleWords.BeforeReply && draft.Effect == "ask")
        {
            draft.Effect = "block";
        }

        holder.Notify();
    }

    public void ChooseSentenceThen(string effect)
    {
        var draft = SentenceDraft!;
        draft.Effect = draft.Checkpoint == RuleWords.BeforeReply && effect == "ask" ? "block" : effect;
        holder.Notify();
    }

    public void ChooseSentenceApplies(string applies)
    {
        SentenceDraft!.Applies = applies;
        holder.Notify();
    }

    public void CancelSentence()
    {
        SentenceDraft = null;
        ReadingNote = null;
        Problem = null;
        holder.Notify();
    }

    public void Edit(BotRuleResponse rule)
    {
        Draft = RuleDraft.Of(rule, TimeZone);
        EditedId = rule.Id;
        SentenceDraft = null;
        ReadingNote = null;
        Problem = null;
        holder.Notify();
    }

    public void CancelDraft()
    {
        Draft = null;
        holder.Notify();
    }

    public void MoveTo(string checkpoint)
    {
        Draft!.MoveTo(checkpoint);
        holder.Notify();
    }

    public void AddCondition()
    {
        Draft!.Conditions.Add(new ConditionDraft { TimeZone = TimeZone });
        holder.Notify();
    }

    public void RemoveCondition(ConditionDraft condition)
    {
        Draft!.Conditions.Remove(condition);
        holder.Notify();
    }

    /// <summary>Changes a part of the rule being written, as a field does.</summary>
    public void Change(Action change)
    {
        change();
        holder.Notify();
    }

    public void Check(HashSet<string> chosen, string value, bool on)
    {
        if (on)
        {
            chosen.Add(value);
        }
        else
        {
            chosen.Remove(value);
        }

        holder.Notify();
    }

    public void ChooseTryTool(string tool)
    {
        tryTool = tool;
        holder.Notify();
    }

    /// <summary>Where the focus should move now, once: the add button when a row went away.</summary>
    public RuleFocus? TakeFocus()
    {
        var wanted = focus is RuleFocus.Add && Draft is null ? focus : null;
        if (wanted is not null)
        {
            focus = null;
        }

        return wanted;
    }

    /// <summary>The undo came back while this section is on screen: put the rule in its place and say so here.</summary>
    public void PutBack(BotRuleResponse saved)
    {
        Announcement = PutBackAnnouncement(saved);
        holder.Rules = With(holder.Rules ?? [], saved);
        holder.Notify();
    }

    public Task Save()
    {
        if (SentenceDraft is { } writing)
        {
            if (!JudgedConfidenceHolds(writing))
            {
                Problem = HowSureProblem;
                holder.Notify();
                return Task.CompletedTask;
            }

            var body = writing.ToBody();
            var tell = FirstReply(body);
            var whole = RepliesWhole(holder.RepliesOf);
            return Send(async () =>
            {
                var saved = EditedId is { } id ? await holder.UpdateRule(id, Kept(id, body)) : await holder.CreateRule(body);
                var said = Said($"Rule saved. {RuleWords.Sentence(saved)}", saved);
                Announcement = tell ? $"{said} {whole}" : said;
                ReplyNote = tell ? whole : null;
                SentenceDraft = null;
                ReadingNote = null;
                sentence = string.Empty;
                return With(holder.Rules!, saved);
            });
        }

        var hardDraft = Draft!;
        if (!JudgedConfidenceHolds(hardDraft))
        {
            Problem = HowSureProblem;
            holder.Notify();
            return Task.CompletedTask;
        }

        var hard = hardDraft.ToBody();
        return Send(async () =>
        {
            var saved = EditedId is { } id ? await holder.UpdateRule(id, Kept(id, hard)) : await holder.CreateRule(hard);
            Announcement = Said($"Rule saved. {RuleWords.Sentence(saved)}", saved);
            ReplyNote = null;
            Draft = null;
            return With(holder.Rules!, saved);
        });
    }

    public Task AddStarter(RuleStarter starter) =>
        Send(async () =>
        {
            var rules = holder.Rules!;
            List<string> sentences = [];

            foreach (var body in starter.Rules)
            {
                var saved = await holder.CreateRule(body);
                rules = With(rules, saved);
                sentences.Add(RuleWords.Sentence(saved));
            }

            Announcement = $"{(sentences.Count == 1 ? "Rule added." : $"{sentences.Count} rules added.")} {string.Join(' ', sentences)}";
            return rules;
        });

    public Task SwitchRule(BotRuleResponse rule, bool on) =>
        Send(async () =>
        {
            var saved = await holder.UpdateRule(rule.Id, new BotRuleBody(rule.Name, on, rule.Checkpoint, rule.Effect, rule.Conditions) { Locked = rule.Locked });
            Announcement = Said($"Rule {(on ? "on" : "off")}. {RuleWords.Sentence(saved)}", saved);
            return With(holder.Rules!, saved);
        });

    /// <summary>Switches an inherited rule for all bots on or off for this bot. A locked rule is refused by the server.</summary>
    public Task SwitchForBot(BotRuleResponse rule, bool on) =>
        Send(async () =>
        {
            var saved = await holder.SetRuleForBot(rule.Id, on);
            Announcement = $"{(on ? "Rule on for this bot." : "Rule off for this bot.")} {RuleWords.Sentence(saved)}";
            return With(holder.Rules!, saved);
        });

    /// <summary>Locks or unlocks a rule for all bots. Locking switches it back on for every bot it was off for.</summary>
    public Task SwitchLock(BotRuleResponse rule, bool locked) =>
        Send(async () =>
        {
            var saved = await holder.UpdateRule(rule.Id, new BotRuleBody(rule.Name, rule.Enabled, rule.Checkpoint, rule.Effect, rule.Conditions) { Locked = locked });
            Announcement = locked
                ? $"Rule locked. No bot can have it switched off. {RuleWords.Sentence(saved)}"
                : $"Rule unlocked. A person can switch it off for one bot. {RuleWords.Sentence(saved)}";
            return With(holder.Rules!, saved);
        });

    public Task Remove(BotRuleResponse rule) =>
        Send(async () =>
        {
            await holder.RemoveRule(rule.Id);
            Announcement = RemovedAnnouncement(rule);
            holder.OfferRuleUndo(rule);
            focus = RuleFocus.Add;

            if (EditedId == rule.Id)
            {
                Draft = null;
                SentenceDraft = null;
                ReadingNote = null;
            }

            return [.. holder.Rules!.Where(other => other.Id != rule.Id)];
        });

    public async Task Try()
    {
        var tried = SentenceDraft ?? (Draft is not null && EditedId is null ? Draft : null);
        if (tried is not null && !JudgedConfidenceHolds(tried))
        {
            TryProblem = HowSureProblem;
            Trial = null;
            holder.Notify();
            return;
        }

        Trying = true;
        TryProblem = null;
        Trial = null;
        holder.Notify();

        try
        {
            var tool = TryOnTool ? TryTool : null;
            var sample = new TryRulesRequest(
                TryCheckpoint,
                tool,
                TryOnTool ? TrySample : null,
                TryOnTool ? null : TrySample,
                SentenceDraft is not null ? SentenceDraft.ToBody() : Draft is not null && EditedId is null ? Draft.ToBody() : null);
            Trial = await holder.TryRules(sample);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RulesSectionViewModel));
            TryProblem = Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            Trying = false;
            holder.Notify();
        }
    }

    /// <summary>The section was closed: the rule being written and what the section said go with it, as on the web.</summary>
    public void Reset()
    {
        sentenceReading++;
        ReplyNote = null;
        (starters, offered) = (RuleStarters.For(TimeZone), null);
        (Draft, SentenceDraft, sentence, ReadingNote, EditedId, Busy, Problem, Announcement, focus) = (null, null, string.Empty, null, null, false, null, null, null);
        (TryCheckpoint, tryTool, TrySample, Trying, TryProblem, Trial) = (RuleWords.BeforeTool, string.Empty, string.Empty, false, null, null);
    }

    #endregion

    #region Private Methods

    // The first enabled sentence rule that runs before a reply is the one that makes replies appear whole.
    private bool FirstReply(BotRuleBody body) =>
        body.Checkpoint == RuleWords.BeforeReply
        && body.Conditions?.Any(condition => condition.Kind == "judged") == true
        && !(holder.Rules ?? []).Any(rule => rule.Id != EditedId && rule.Enabled && rule.Checkpoint == RuleWords.BeforeReply);

    // A changed rule keeps its lock: the form does not show one, and the lock is changed on its own switch.
    private BotRuleBody Kept(Guid id, BotRuleBody body) =>
        body with { Locked = holder.Rules?.FirstOrDefault(rule => rule.Id == id)?.Locked ?? false };

    // A sentence keeps how sure on the draft. The condition editor keeps it on each judged condition.
    private bool JudgedConfidenceHolds(RuleDraft draft) =>
        ReferenceEquals(draft, SentenceDraft)
            ? RuleDraft.ConfidenceHolds(draft.Confidence)
            : draft.Conditions.All(condition => condition.Kind != "judged" || RuleDraft.ConfidenceHolds(condition.Confidence));

    // What is read out about a saved rule: what was done, and whatever the server notes about the rule.
    private static string Said(string done, BotRuleResponse saved) => string.Join(' ', [done, .. saved.Notes]);

    // Inherited rules (the space's, then the bots above) come first, as a run reads them; a bot's own rules keep their order.
    private static IReadOnlyList<BotRuleResponse> With(IReadOnlyList<BotRuleResponse> rules, BotRuleResponse saved) =>
        [.. rules.Where(rule => rule.Id != saved.Id).Append(saved).OrderByDescending(rule => rule.Inherited).ThenBy(rule => rule.Inherited ? 0 : rule.Position)];

    private async Task Send(Func<Task<IReadOnlyList<BotRuleResponse>>> change)
    {
        Busy = true;
        Problem = null;
        ReplyNote = null;
        holder.Notify();

        try
        {
            holder.Rules = await change();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RulesSectionViewModel));
            Problem = Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            Busy = false;
            holder.Notify();
        }
    }

    #endregion
}
