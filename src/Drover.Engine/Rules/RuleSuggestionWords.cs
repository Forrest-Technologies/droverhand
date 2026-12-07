namespace Drover.Engine.Rules;

/// <summary>
/// The words a suggestion shows for what the rule would do. These are what the card shows, so they say the same
/// thing the editor says when it reads a rule back: when the bot checks, and what it does then.
/// </summary>
public static class RuleSuggestionWords
{
    #region Public Methods

    public static string WhatItDoes(RuleCheckpoint checkpoint, RuleEffect effect, RuleSuggestionScope? scope) =>
        $"{When(checkpoint, scope)} {Then(effect)}";

    private static string When(RuleCheckpoint checkpoint, RuleSuggestionScope? scope) => checkpoint switch
    {
        RuleCheckpoint.BeforeTool => scope is RuleSuggestionScope.All ? "Before every tool." : "Before a tool that changes something.",
        _ => "Before the bot replies.",
    };

    private static string Then(RuleEffect effect) => effect switch
    {
        RuleEffect.Ask => "Asks you.",
        RuleEffect.Block => "Holds the bot to it.",
        _ => "Stops the run.",
    };

    #endregion
}
