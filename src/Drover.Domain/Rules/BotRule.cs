namespace Drover.Domain.Rules;

/// <summary>
/// A hard rule a person wrote on a bot, or on the space for every bot in it. A bot's rule binds the bot and every
/// bot beneath it; a bot beneath can add rules of its own and can never remove or loosen this one. A space rule
/// (<see cref="BotId"/> is null) binds every bot in the space, including one made later, and is checked before any
/// bot's own. Rules are data: they are checked by code, at call time.
/// </summary>
public sealed class BotRule : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    /// <summary>The bot the rule was written on, or null for a rule every bot in the space follows.</summary>
    public Guid? BotId { get; set; }

    public required string Name { get; set; }

    /// <summary>A rule that is switched off is kept and not checked.</summary>
    public bool Enabled { get; set; } = true;

    /// <summary>The rule's place among the bot's own rules, or among the space's, from zero.</summary>
    public int Position { get; set; }

    public RuleCheckpoint Checkpoint { get; set; }

    public RuleEffect Effect { get; set; }

    /// <summary>Every one must hold for the rule to apply. None means the rule always applies.</summary>
    public List<RuleCondition> Conditions { get; set; } = [];

    /// <summary>
    /// A space rule that cannot be switched off for one bot. Only a space rule can be locked; a bot's own rule
    /// already binds everything beneath it.
    /// </summary>
    public bool Locked { get; set; }

    /// <summary>
    /// The bots a space rule that is not locked is switched off for, each by a person. Always empty on a bot's own
    /// rule and on a locked one.
    /// </summary>
    public List<Guid> OffForBotIds { get; set; } = [];

    public Guid? CreatedByUserId { get; set; }

    public Guid? ManagingBotId { get; set; }

    /// <summary>Whether the rule is for every bot in the space rather than written on one bot.</summary>
    public bool ForAllBots => BotId is null;

    #endregion
}
