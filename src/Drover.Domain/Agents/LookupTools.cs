namespace Drover.Domain.Agents;

/// <summary>
/// The tools a run gives every bot that are not in the catalog and need no grant: the two it lists in place of the tool
/// servers' tools it has no room for, which only find tools and pass calls on (every call they pass on meets the gate
/// as the real tool), and the one that reads more of a long result this run's own tools already returned.
/// </summary>
public static class LookupTools
{
    #region Constants

    public const string FindName = "tools_find";

    public const string UseName = "tools_use";

    public const string ReadResultName = "tool_result_read";

    #endregion

    #region Public Methods

    /// <summary>Whether the model name is one of these tools.</summary>
    public static bool Is(string modelName) => modelName is FindName or UseName or ReadResultName;

    #endregion
}
