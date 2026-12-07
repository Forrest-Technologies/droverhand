namespace Drover.Contracts.Rules;

/// <summary>
/// A suggested rule as the person it was made for sees it, in the message response and as the answer to the answer
/// route. <see cref="Sentence"/> is the person's own sentence, word for word. <see cref="WhatItDoes"/> says what
/// the rule would do, in the same words the editor uses. <see cref="Status"/> is waiting, added, declined, or
/// closed. <see cref="ClosedReason"/> says why a closed suggestion closed: "bot_removed", "no_longer_editor", or
/// "judged_rules_off". <see cref="AllBots"/> says the yes added the rule for every bot in the space. Nobody else is
/// ever sent this.
/// </summary>
public sealed record RuleSuggestionResponse(
    Guid Id,
    Guid MessageId,
    Guid BotId,
    string Sentence,
    string WhatItDoes,
    string Status,
    Guid? RuleId = null,
    string? ClosedReason = null)
{
    #region Properties

    public bool AllBots { get; init; }

    #endregion
}

/// <summary>
/// What the answer route takes. <c>answer</c> is "yes" or "no"; anything else is refused. With yes,
/// <c>allBots</c> adds the rule for every bot in the space instead of the bot the suggestion was made for.
/// </summary>
public sealed record AnswerRuleSuggestionRequest(string? Answer, bool AllBots = false);
