namespace Drover.Contracts.Bots;

/// <summary>Why a tool cannot be used yet, whatever a bot's grant for it says.</summary>
public static class ToolSetup
{
    #region Constants

    /// <summary>The space has no decision model that is connected and passed its last test.</summary>
    public const string DecisionModel = "decision_model";

    /// <summary>This server does not offer the tool: a deployment rule keeps it off.</summary>
    public const string ServerOff = "server_off";

    #endregion
}
