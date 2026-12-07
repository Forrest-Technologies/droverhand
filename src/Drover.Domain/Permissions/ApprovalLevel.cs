namespace Drover.Domain.Permissions;

/// <summary>
/// Which calls on a tool granted Ask still need a person. Declared from strictest to loosest, so a lower value is
/// stricter: deployment policy, space, ancestors and bot each pick one, and the strictest that applies decides. A level
/// only reads a grant of Ask: it never grants a tool, never turns Allow into Ask or Off into anything, and never changes
/// a rule, a tool that always asks, or a check a tool makes of its own calls. The stored number is the member's value,
/// so the members keep their numbers.
/// </summary>
public enum ApprovalLevel
{
    /// <summary>Every call on a tool granted Ask needs a person. What a grant of Ask always meant.</summary>
    AskBeforeWrites = 0,

    /// <summary>
    /// Only a call on a risky tool (<see cref="ToolRisk.Risky"/>) needs a person: one that reaches outside the space,
    /// costs money, deletes, uses the bot's computer, or sets up unattended work. Other Ask calls run.
    /// </summary>
    AskBeforeRisky = 1,

    /// <summary>No call needs a person because of a grant of Ask. Rules and the tools that always ask still apply.</summary>
    NeverAsk = 2,
}
