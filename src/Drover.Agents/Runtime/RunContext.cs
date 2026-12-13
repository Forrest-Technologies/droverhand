namespace Drover.Agents.Runtime;

/// <summary>The state one run's agent shares between its history provider, tool gate, tools, and event translation.</summary>
public sealed class RunContext(RunExecution execution, IRunGovernor governor, RunDatabase database, ChatThread thread)
{
    #region Private Fields

    private readonly ConcurrentDictionary<string, bool> errors = new(StringComparer.Ordinal);

    private readonly ConcurrentDictionary<RequestedCall, TaskCompletionSource> finished = [];

    private readonly ConcurrentDictionary<RequestedCall, IReadOnlyList<FunctionCallContent>> batches = [];

    private readonly object requestedCallsLock = new();

    private readonly Dictionary<RequestedCall, int> earlierCallsOfSameTool = [];

    private readonly Dictionary<string, int> requestedCallsOfTool = [];

    private readonly HashSet<RequestedCall> notedCalls = [];

    private ShownImage? imageForNextCall;

    private HashSet<string> unlisted = [];

    #endregion

    #region Properties

    public RunExecution Execution => execution;

    public IRunGovernor Governor => governor;

    public RunDatabase Database => database;

    public ChatThread Thread => thread;

    #endregion

    #region Public Methods

    /// <summary>Notes the tools the model is not listed, which it reaches through <c>tools_use</c>.</summary>
    public void NoteUnlisted(IEnumerable<string> names) => unlisted = [.. names];

    /// <summary><c>tools.use</c> for a tool the model reaches through the lookup, and null for a listed tool.</summary>
    public string? ViaOf(string name) => unlisted.Contains(name) ? ToolLookup.Via : null;

    public ToolDefinition? FindTool(string name) =>
        execution.Tools.FirstOrDefault(tool => string.Equals(tool.Name, name, StringComparison.Ordinal));

    public ToolCall NewToolCallRow(Guid id, Guid toolId, string toolName, JsonElement arguments) => new()
    {
        Id = id,
        AudienceUserId = thread.AudienceUserId,
        RunId = execution.RunId,
        ThreadId = thread.Id,
        ToolId = toolId,
        ToolName = toolName,
        ToolDefinitionHash = execution.Tools.FirstOrDefault(tool => tool.ToolId == toolId)?.DefinitionHash,
        Arguments = governor.Redact(arguments),
    };

    public bool IsReadOnly(string toolName) => FindTool(toolName)?.Sensitivity is ToolSensitivity.Read;

    public void RecordOutcome(string callId, bool isError) => errors[callId] = isError;

    public bool WasError(string callId) => errors.TryGetValue(callId, out var isError) && isError;

    /// <summary>Remembers the tool calls one model response asked for, in the order it listed them.</summary>
    public void NoteRequestedCalls(IReadOnlyList<FunctionCallContent> calls)
    {
        lock (requestedCallsLock)
        {
            foreach (var call in calls)
            {
                var requested = new RequestedCall(call.Name, call.CallId);
                batches[requested] = calls;
                NoteRequestedCallCount(requested);
            }
        }
    }

    /// <summary>Records a call entering the gate when no history provider recorded its response batch.</summary>
    public void EnsureRequestedCall(string toolName, string callId)
    {
        var requested = new RequestedCall(toolName, callId);

        lock (requestedCallsLock)
        {
            if (notedCalls.Contains(requested))
            {
                return;
            }

            batches[requested] = [new FunctionCallContent(callId, toolName)];
            NoteRequestedCallCount(requested);
        }
    }

    /// <summary>Restores requested calls from this run's persisted assistant messages after a pause or restart.</summary>
    public void RestoreRequestedCalls(IEnumerable<Message> messages, IReadOnlySet<Guid> finishedToolCallIds)
    {
        var requested = new Dictionary<string, List<RequestedCall>>(StringComparer.Ordinal);

        foreach (var message in messages.Where(message => message.RunId == execution.RunId))
        {
            if (message.Role is MessageRole.Assistant)
            {
                var calls = message.ToChatMessage().Contents.OfType<FunctionCallContent>().ToList();
                NoteRequestedCalls(calls);

                foreach (var call in calls)
                {
                    if (!requested.TryGetValue(call.CallId, out var matches))
                    {
                        matches = [];
                        requested.Add(call.CallId, matches);
                    }

                    var restored = new RequestedCall(call.Name, call.CallId);
                    if (!matches.Contains(restored))
                    {
                        matches.Add(restored);
                    }
                }
            }

            foreach (var result in message.Parts.OfType<ToolResultPart>())
            {
                if (requested.TryGetValue(result.CallId, out var matches))
                {
                    FinishRestored(matches, fromEnd: false);
                }
            }
        }

        if (finishedToolCallIds.Count == 0)
        {
            return;
        }

        foreach (var (callId, matches) in requested)
        {
            if (finishedToolCallIds.Contains(ToolCallIds.For(execution.RunId, callId)))
            {
                FinishRestored(matches, fromEnd: true);
            }
        }
    }

    /// <summary>The calls listed before this one in the same model response.</summary>
    public IEnumerable<FunctionCallContent> CallsRequestedBefore(string toolName, string callId)
    {
        var requested = new RequestedCall(toolName, callId);
        return batches.TryGetValue(requested, out var calls)
            ? calls.TakeWhile(call => new RequestedCall(call.Name, call.CallId) != requested)
            : throw new InvalidOperationException(
                $"Tool call {callId} for {toolName} was not recorded in its model response.");
    }

    /// <summary>Counts earlier requests for the same tool across every response in this run.</summary>
    public int EarlierCallsOfSameTool(string toolName, string callId)
    {
        lock (requestedCallsLock)
        {
            return earlierCallsOfSameTool.TryGetValue(new RequestedCall(toolName, callId), out var count)
                ? count
                : throw new InvalidOperationException(
                    $"Tool call {callId} for {toolName} has no recorded request count.");
        }
    }

    /// <summary>Completes when the call with this id has finished, whether it ran, failed, or was refused.</summary>
    public Task Finished(string toolName, string callId) => Completion(new RequestedCall(toolName, callId)).Task;

    public void MarkFinished(string toolName, string callId) => MarkFinished(new RequestedCall(toolName, callId));

    /// <summary>Completes a current call when its result has no catalog completion path.</summary>
    public void MarkFinishedFromResult(string callId)
    {
        lock (requestedCallsLock)
        {
            var matching = notedCalls.Where(call => call.CallId == callId).ToList();
            if (matching.Count == 0)
            {
                return;
            }

            var pending = matching.Where(call => !HasFinished(call)).ToList();
            if (pending.Count != 1)
            {
                return;
            }

            var call = pending[0];
            if (FindTool(call.ToolName) is not null)
            {
                return;
            }

            // Catalog calls finish through the gate or through history repair. A framework rejection can be stale
            // while one of those calls is replaying, so only settle a call that has no catalog completion path.
            MarkFinished(call);
        }
    }

    /// <summary>
    /// Keeps a tool's picture for the model's next call. Only the latest is kept: an older screenshot shows a screen
    /// that is no longer there.
    /// </summary>
    public void ShowOnNextModelCall(string callId, string toolName, ToolImage image) =>
        Interlocked.Exchange(ref imageForNextCall, new ShownImage(callId, toolName, image));

    /// <summary>The picture kept for the next model call, which only that call sees. Null when there is none.</summary>
    public ShownImage? TakeImageForModelCall() => Interlocked.Exchange(ref imageForNextCall, null);

    #endregion

    #region Private Methods

    // History answers the earliest outstanding request. A finished row settles the latest remaining match.
    private void FinishRestored(List<RequestedCall> matches, bool fromEnd)
    {
        var index = fromEnd
            ? matches.FindLastIndex(call => !HasFinished(call))
            : matches.FindIndex(call => !HasFinished(call));
        if (index >= 0)
        {
            MarkFinished(matches[index]);
        }
    }

    private TaskCompletionSource Completion(RequestedCall call) =>
        finished.GetOrAdd(call, _ => new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously));

    private bool HasFinished(RequestedCall call) =>
        finished.TryGetValue(call, out var completion) && completion.Task.IsCompleted;

    private void MarkFinished(RequestedCall call) => Completion(call).TrySetResult();

    private void NoteRequestedCallCount(RequestedCall requested)
    {
        if (!notedCalls.Add(requested))
        {
            return;
        }

        var earlierCount = requestedCallsOfTool.GetValueOrDefault(requested.ToolName);
        earlierCallsOfSameTool[requested] = earlierCount;
        requestedCallsOfTool[requested.ToolName] = earlierCount + 1;
    }

    #endregion

    #region Nested Types

    private readonly record struct RequestedCall(string ToolName, string CallId);

    #endregion
}
