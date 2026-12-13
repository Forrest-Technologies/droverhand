namespace Drover.Domain.Agents;

/// <summary>
/// The two tools a run lists in place of the tool servers' tools it has no room for. They are not in the catalog and
/// no grant covers them: they only find tools and pass calls on, and every call they pass on meets the gate as the
/// real tool.
/// </summary>
public static class LookupTools
{
    #region Constants

    public const string FindName = "tools_find";

    public const string UseName = "tools_use";

    #endregion

    #region Public Methods

    /// <summary>Whether the model name is one of the two lookup tools.</summary>
    public static bool Is(string modelName) => modelName is FindName or UseName;

    #endregion
}
