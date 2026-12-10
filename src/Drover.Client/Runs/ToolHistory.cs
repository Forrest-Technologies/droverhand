namespace Drover.Client.Runs;

/// <summary>
/// The tool calls of a thread's past runs, rebuilt from their logs by <see cref="RunReducer"/>, so a call shows the
/// same after a reload as it did live. Calls are found by their id, which is also the id of the message part that
/// made the call.
/// </summary>
public static class ToolHistory
{
    #region Public Methods

    /// <summary>
    /// The calls in a thread's tool events, as <c>ListToolEvents</c> returns them. The events of
    /// <paramref name="activeRunId"/>, the run still working, are left out: it is watched, and its own view is newer.
    /// A run that is over has stopped every call that was still open in its log, such as one that waited for an
    /// answer when the run was cancelled. The events of a run that a call handed work to are applied under that call,
    /// as a live stream applies them; they always come after the call's <c>delegation.started</c>.
    /// </summary>
    public static ImmutableDictionary<Guid, ToolCallView> From(IEnumerable<RunEventResponse> events, Guid? activeRunId = null)
    {
        Dictionary<Guid, Guid> runToRoot = [];
        Dictionary<Guid, List<RunEventResponse>> grouped = [];

        foreach (var stored in events)
        {
            if (!runToRoot.TryGetValue(stored.RunId, out var rootId))
            {
                rootId = stored.RunId;
                runToRoot[rootId] = rootId;
            }

            if (stored.Type is RunEventTypes.DelegationStarted)
            {
                var started = RunEventTypes.Read<DelegationStarted>(stored);
                runToRoot.TryAdd(started.ChildRunId, rootId);
            }

            if (rootId == activeRunId)
            {
                continue;
            }

            if (!grouped.TryGetValue(rootId, out var bucket))
            {
                bucket = [];
                grouped[rootId] = bucket;
            }

            bucket.Add(stored);
        }

        if (grouped.Count == 0)
        {
            return [];
        }

        var builder = ImmutableDictionary.CreateBuilder<Guid, ToolCallView>();
        foreach (var (rootId, bucket) in grouped)
        {
            var view = RunReducer.Apply(RunView.Start(rootId), bucket);
            foreach (var tool in view.ToolCalls)
            {
                builder[tool.ToolCallId] = tool.Settled();
            }
        }

        return builder.ToImmutable();
    }

    /// <summary>The history with a run's calls added, or replaced where the history had them already.</summary>
    public static ImmutableDictionary<Guid, ToolCallView> With(this ImmutableDictionary<Guid, ToolCallView> history, RunView? run) =>
        run is null ? history : history.SetItems(run.ToolCalls.Select(tool => KeyValuePair.Create(tool.ToolCallId, tool)));

    #endregion
}
