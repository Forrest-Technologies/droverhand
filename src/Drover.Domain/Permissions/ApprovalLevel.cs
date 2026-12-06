namespace Drover.Domain.Permissions;

/// <summary>
/// Which calls on a tool granted Ask still need a person. Declared from strictest to loosest, so a lower value is
/// stricter: deployment policy, space and bot each pick one, and the strictest that applies decides. A level only
/// reads a grant of Ask: it never grants a tool, never turns Allow into Ask or Off into anything, and never changes a
/// rule, a tool that always asks, or a check a tool makes of its own calls. The stored number is the member's value,
/// so the members keep their numbers.
/// </summary>
public enum ApprovalLevel
{
    /// <summary>Every call on a tool granted Ask needs a person. What a grant of Ask always meant.</summary>
    AskBeforeWrites = 0,

    /// <summary>Only a call on a tool that spends money or uses a computer needs a person. Other Ask calls run.</summary>
    AskBeforePurchases = 1,

    /// <summary>No call needs a person because of a grant of Ask. Rules and the tools that always ask still apply.</summary>
    NeverAsk = 2,
}
