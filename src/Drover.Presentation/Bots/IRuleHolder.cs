namespace Drover.Ui.Bots;

/// <summary>
/// Whose rules the Rules section shows and changes: one bot's, in the bot editor, or the space's rules for all bots,
/// on the Rules screen. The section asks the holder for what it shows and sends every change through it.
/// </summary>
public interface IRuleHolder
{
    /// <summary>The space the rules are in.</summary>
    Guid SpaceId { get; }

    /// <summary>True for the space's rules for all bots, which have no bot's tools to name and no sentence reading yet.</summary>
    bool ForAllBots { get; }

    /// <summary>The rules shown, or null while they load.</summary>
    IReadOnlyList<BotRuleResponse>? Rules { get; set; }

    /// <summary>The rules the space's extensions offer as starters.</summary>
    IReadOnlyList<RuleStarter> ExtensionStarters { get; }

    /// <summary>Whether this server takes a written pattern in a rule.</summary>
    bool WrittenPatterns { get; }

    /// <summary>Whether a rule can be written as one sentence here.</summary>
    string SentenceRules { get; }

    /// <summary>The names of the tools a rule may name, in order.</summary>
    IReadOnlyList<string> RuleToolNames { get; }

    /// <summary>Whose replies a rule that reads a whole reply holds back, as a person says it.</summary>
    string RepliesOf { get; }

    /// <summary>Tells the screen that something it shows has changed.</summary>
    void Notify();

    /// <summary>Offers to put back a rule that was just removed.</summary>
    void OfferRuleUndo(BotRuleResponse rule);

    Task<BotRuleResponse> CreateRule(BotRuleBody body);

    Task<BotRuleResponse> UpdateRule(Guid ruleId, BotRuleBody body);

    Task RemoveRule(Guid ruleId);

    /// <summary>Reads a sentence into a rule. Only a bot's rules offer this.</summary>
    Task<SentenceReading> ReadRuleSentence(string sentence);

    /// <summary>What the rules would do with a sample. Only a bot's rules offer this.</summary>
    Task<TryRulesResponse> TryRules(TryRulesRequest sample);

    /// <summary>Switches a rule for all bots on or off for the bot whose rules these are. Only a bot's rules offer this.</summary>
    Task<BotRuleResponse> SetRuleForBot(Guid ruleId, bool switchedOn);
}
