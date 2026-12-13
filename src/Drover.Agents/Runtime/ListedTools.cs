namespace Drover.Agents.Runtime;

/// <summary>
/// Which of a run's tools the model is shown by name. Built-in tools always are. When the run has more tools than the
/// limit, the tool servers' tools fill what is left of it, at least <c>likely</c> of them: first those in
/// <c>preferred</c> (recently used, then matching the person's message), then the rest in list order. The others are
/// reached through <c>tools_find</c> and <c>tools_use</c>. The split is made once per run, so the list the model is
/// sent is the same on every call of the run.
/// </summary>
public static class ListedTools
{
    #region Public Methods

    public static ToolSplit Split(IReadOnlyList<ToolDefinition> tools, int limit, int likely = 0, IReadOnlyList<Guid>? preferred = null)
    {
        if (limit <= 0 || tools.Count <= limit)
        {
            return new(tools, []);
        }

        var builtins = tools.Count(tool => !tool.DefinedByServer);
        var room = Math.Max(limit - builtins, Math.Max(0, likely));
        var server = tools.Where(tool => tool.DefinedByServer).ToList();
        var rank = (preferred ?? [])
            .Distinct()
            .Select((id, index) => (id, index))
            .ToDictionary(entry => entry.id, entry => entry.index);
        HashSet<ToolDefinition> chosen =
        [
            .. server
                .Select((tool, index) => (Tool: tool, Order: rank.TryGetValue(tool.ToolId, out var place) ? place : rank.Count + index))
                .OrderBy(entry => entry.Order)
                .Take(room)
                .Select(entry => entry.Tool),
        ];

        // Both lists keep the run's own order, so what the model is sent does not depend on the ranking.
        return new([.. tools.Where(tool => !tool.DefinedByServer || chosen.Contains(tool))], [.. server.Where(tool => !chosen.Contains(tool))]);
    }

    #endregion
}

/// <summary>The tools listed for the model, and the ones it finds and calls through the lookup.</summary>
public sealed record ToolSplit(IReadOnlyList<ToolDefinition> Direct, IReadOnlyList<ToolDefinition> Lookup);
