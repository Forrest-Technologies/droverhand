namespace Drover.Client;

/// <summary>Suggested rules a conversation offers to keep, and rules for every bot in a space.</summary>
public sealed partial class DroverApi
{
    #region Rule Suggestions

    /// <summary>
    /// Answers a suggested rule. Yes adds it, to the bot it was made for or, with <paramref name="allBots"/>, for every
    /// bot in the space. No leaves it unadded. A suggestion that was declined can still be added.
    /// </summary>
    public Task<RuleSuggestionResponse> AnswerRuleSuggestion(
        Guid spaceId,
        Guid suggestionId,
        bool yes,
        bool allBots = false,
        CancellationToken cancellationToken = default) =>
        Post<RuleSuggestionResponse>(
            $"{Space(spaceId)}/rule-suggestions/{suggestionId}/answer",
            new AnswerRuleSuggestionRequest(yes ? "yes" : "no", allBots),
            cancellationToken);

    #endregion

    #region Rules For All Bots

    /// <summary>The rules every bot in the space follows, before its own, in order.</summary>
    public Task<List<BotRuleResponse>> ListSpaceRules(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<List<BotRuleResponse>>($"{Space(spaceId)}/rules", cancellationToken);

    /// <summary>What a rule for all bots may use on this server.</summary>
    public Task<BotRuleOptions> GetSpaceRuleOptions(Guid spaceId, CancellationToken cancellationToken = default) =>
        Get<BotRuleOptions>($"{Space(spaceId)}/rules/options", cancellationToken);

    public Task<BotRuleResponse> CreateSpaceRule(Guid spaceId, BotRuleBody rule, CancellationToken cancellationToken = default) =>
        Post<BotRuleResponse>($"{Space(spaceId)}/rules", rule, cancellationToken);

    public Task<BotRuleResponse> UpdateSpaceRule(Guid spaceId, Guid ruleId, BotRuleBody rule, CancellationToken cancellationToken = default) =>
        Send<BotRuleResponse>(HttpMethod.Put, $"{Space(spaceId)}/rules/{ruleId}", rule, cancellationToken);

    public Task RemoveSpaceRule(Guid spaceId, Guid ruleId, CancellationToken cancellationToken = default) =>
        SendForNothing(HttpMethod.Delete, $"{Space(spaceId)}/rules/{ruleId}", cancellationToken);

    /// <summary>Switches a rule for all bots on or off for one bot. A locked rule cannot be switched off.</summary>
    public Task<BotRuleResponse> SetSpaceRuleForBot(Guid spaceId, Guid botId, Guid ruleId, bool on, CancellationToken cancellationToken = default) =>
        Send<BotRuleResponse>(HttpMethod.Put, $"{Space(spaceId)}/bots/{botId}/space-rules/{ruleId}", new SpaceRuleForBotRequest(on), cancellationToken);

    #endregion
}
