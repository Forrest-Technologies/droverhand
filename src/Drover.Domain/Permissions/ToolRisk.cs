namespace Drover.Domain.Permissions;

/// <summary>
/// Whether a call on a tool granted Ask still needs a person at <see cref="ApprovalLevel.AskBeforeRisky"/>. Every
/// built-in tool states one; a tool server's tool is risky unless it is marked read-only. A tool that states none counts
/// as risky.
/// </summary>
public enum ToolRisk
{
    /// <summary>Not stated. Counts as <see cref="Risky"/>, and a rule test fails for a built-in tool left here.</summary>
    Unstated = 0,

    /// <summary>Stays inside the space and costs nothing: it runs without a person at the middle level.</summary>
    Contained = 1,

    /// <summary>Reaches outside the space, costs money, deletes, uses the bot's computer, or sets up unattended work.</summary>
    Risky = 2,
}
