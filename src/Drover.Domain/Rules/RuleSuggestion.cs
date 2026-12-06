namespace Drover.Domain.Rules;

/// <summary>What became of a suggested rule. A suggestion starts waiting; a person's answer moves it once.</summary>
public enum RuleSuggestionStatus
{
    /// <summary>Stored, waiting for the person it was made for.</summary>
    Waiting,

    /// <summary>The person said yes. The rule exists; <see cref="RuleSuggestion.RuleId"/> names it.</summary>
    Added,

    /// <summary>The person said no, or has never answered and the suggestion was made moot.</summary>
    Declined,

    /// <summary>It can no longer be added: the bot is gone, the person may no longer edit its rules, or rules written as a sentence are off.</summary>
    Closed,
}

/// <summary>Which tools a suggested rule covers, when it covers tools at all.</summary>
public enum RuleSuggestionScope
{
    /// <summary>Only tools that change something (write and critical).</summary>
    Changes,

    /// <summary>Every tool, including ones that only read.</summary>
    All,
}

/// <summary>
/// A standing rule a person seems to have stated in one of their own messages, offered back for them to keep.
/// The statement is always their own sentence, word for word: a decision model picks which one, never what it says.
/// The suggestion narrows to nothing until they say yes; it never changes what a run may do.
/// </summary>
public sealed class RuleSuggestion : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    /// <summary>
    /// The audience of the conversation it came from, so the row reaches exactly who the message reaches. The API
    /// shows it to its author alone.
    /// </summary>
    public Guid AudienceUserId { get; set; }

    public Guid ThreadId { get; set; }

    public Guid MessageId { get; set; }

    public Guid BotId { get; set; }

    /// <summary>The person the suggestion is for. Nobody else may answer it.</summary>
    public Guid UserId { get; set; }

    /// <summary>The sentence as the person wrote it, nothing added or taken away.</summary>
    public required string Statement { get; set; }

    /// <summary>A hash of the sentence lowered and trimmed, so the same sentence is told apart from a different one.</summary>
    public required string StatementKey { get; set; }

    public RuleCheckpoint Checkpoint { get; set; }

    public RuleEffect Effect { get; set; }

    /// <summary>Which tools a before_tool suggestion covers. Null for a before_reply one, where tools are not involved.</summary>
    public RuleSuggestionScope? ToolScope { get; set; }

    public RuleSuggestionStatus Status { get; set; } = RuleSuggestionStatus.Waiting;

    /// <summary>Why the suggestion was closed without a yes or a no: "bot_removed", "no_longer_editor", or "judged_rules_off". Null until closed.</summary>
    public string? ClosedReason { get; set; }

    /// <summary>The rule the suggestion became, once the person said yes. Not a foreign key: the rule may be removed while this row keeps the fact.</summary>
    public Guid? RuleId { get; set; }

    /// <summary>Whether the yes added the rule for every bot in the space instead of the bot it was made for.</summary>
    public bool ForAllBots { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset? DecidedAt { get; set; }

    #endregion
}
