namespace Drover.Agents.Runtime;

/// <summary>
/// Which of a run's tools the model is shown by name. A bot granted several tool servers can carry hundreds of
/// definitions, and every one is sent on every model call: that costs tokens on each step, pushes conversation out of
/// the context window, and makes the model choose worse. Past the limit, the rest are found and called through
/// <see cref="ToolLookup"/>.
/// </summary>
public static class ListedTools
{
    #region Public Methods

    /// <summary>
    /// Splits a run's tools once, when the run starts; the split does not change during the run. Every built-in tool
    /// stays listed. Tool servers' tools follow in the order given until the listed set holds <paramref name="limit"/>
    /// tools, and the rest go to the lookup set. A limit of zero or less, or a run with no more tools than the limit,
    /// lists every tool.
    /// </summary>
    public static ToolSplit Split(IReadOnlyList<ToolDefinition> tools, int limit)
    {
        if (limit <= 0 || tools.Count <= limit)
        {
            return new(tools, []);
        }

        List<ToolDefinition> direct = [.. tools.Where(tool => !tool.DefinedByServer)];
        List<ToolDefinition> lookup = [];

        foreach (var tool in tools.Where(tool => tool.DefinedByServer))
        {
            (direct.Count < limit ? direct : lookup).Add(tool);
        }

        return new(direct, lookup);
    }

    #endregion
}

/// <summary>A run's tools: the ones the model is shown by name, and the ones it finds through the lookup tools.</summary>
public sealed record ToolSplit(IReadOnlyList<ToolDefinition> Direct, IReadOnlyList<ToolDefinition> Lookup);
