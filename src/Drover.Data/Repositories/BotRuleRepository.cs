namespace Drover.Data.Repositories;

/// <summary>
/// A rule with the bot it was written on, for a bot that follows it. A space rule has no bot name and the distance
/// <see cref="SpaceDistance"/>, farther than any bot above. <see cref="OffHere"/> is a space rule a person switched
/// off for this bot: it is listed so it can be switched back on, and it is not checked.
/// </summary>
public sealed record InheritedRule(BotRule Rule, string BotName, int Distance, bool OffHere = false)
{
    #region Constants

    public const int SpaceDistance = int.MaxValue;

    #endregion
}

/// <summary>
/// Bot rules. A bot follows the space's rules, then those of every bot above it, which is one join on the ancestors
/// table, then its own.
/// </summary>
public sealed class BotRuleRepository(DroverDbContext db)
{
    #region Public Methods

    public void Add(BotRule rule) => db.BotRules.Add(rule);

    public void Remove(BotRule rule) => db.BotRules.Remove(rule);

    /// <summary>The bot's own rules, tracked, in their order.</summary>
    public Task<List<BotRule>> GetRules(Guid botId, CancellationToken cancellationToken) =>
        db.BotRules.Where(rule => rule.BotId == botId).OrderBy(rule => rule.Position).ThenBy(rule => rule.Id).ToListAsync(cancellationToken);

    /// <summary>The rules for every bot in the space, tracked, in their order.</summary>
    public Task<List<BotRule>> GetSpaceRules(CancellationToken cancellationToken) =>
        db.BotRules.Where(rule => rule.BotId == null).OrderBy(rule => rule.Position).ThenBy(rule => rule.Id).ToListAsync(cancellationToken);

    /// <summary>
    /// Every rule the bot follows: the space's first, then those of the bots above it, the furthest first, then its
    /// own, each level's in its order. A removed bot still binds the bots left beneath it; bots moved up carry its
    /// rules as their own. A space rule switched off for this bot is listed, marked, so the editor can show it.
    /// </summary>
    public async Task<List<InheritedRule>> ListRulesAlongPath(Guid botId, CancellationToken cancellationToken)
    {
        var space = await db.BotRules.AsNoTracking()
            .Where(rule => rule.BotId == null)
            .OrderBy(rule => rule.Position)
            .ThenBy(rule => rule.Id)
            .ToListAsync(cancellationToken);

        var rows = await db.BotAncestors.AsNoTracking()
            .Where(path => path.DescendantBotId == botId)
            .Join(db.BotRules.AsNoTracking(), path => (Guid?)path.AncestorBotId, rule => rule.BotId, (path, rule) => new { path.Distance, Rule = rule })
            .Join(db.Bots.AsNoTracking(), found => found.Rule.BotId, bot => (Guid?)bot.Id, (found, bot) => new { found.Distance, found.Rule, bot.Name })
            .ToListAsync(cancellationToken);

        return [
            .. space.Select(rule => new InheritedRule(rule, string.Empty, InheritedRule.SpaceDistance, rule.OffForBotIds.Contains(botId))),
            .. rows
            .OrderByDescending(found => found.Distance)
            .ThenBy(found => found.Rule.Position)
            .ThenBy(found => found.Rule.Id)
            .Select(found => new InheritedRule(found.Rule, found.Name, found.Distance)),
        ];
    }

    #endregion
}
