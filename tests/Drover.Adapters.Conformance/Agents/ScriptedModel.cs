namespace Drover.Adapters.Conformance.Agents;

/// <summary>What the scripted model does in one call, in order.</summary>
public abstract record ModelOutput;

/// <summary>Streams one chunk of text.</summary>
public sealed record TextOutput(string Text) : ModelOutput;

/// <summary>Asks for a tool call.</summary>
public sealed record ToolCallOutput(string CallId, string ToolName, string ArgumentsJson = "{}") : ModelOutput;

/// <summary>Stops in the middle of the call until it is cancelled. A host abandoned here is a killed process.</summary>
public sealed record PauseOutput : ModelOutput;


/// <summary>One message the model received, reduced to what a test asserts on.</summary>
public sealed record SeenMessage(string Role, string Summary);


/// <summary>
/// A model that answers each call with the next scripted turn and remembers every request. It stands for the
/// provider, outside any Drover process, so it outlives a host that is killed and restarted.
/// </summary>
public sealed class ScriptedModel(params IReadOnlyList<ModelOutput>[] turns)
{
    #region Private Fields

    private readonly ConcurrentQueue<IReadOnlyList<ModelOutput>> remaining = new(turns);

    private readonly ConcurrentQueue<IReadOnlyList<SeenMessage>> requests = new();

    private readonly ConcurrentQueue<string?> instructions = new();

    private readonly ConcurrentQueue<IReadOnlyList<string>> offered = new();

    private readonly TaskCompletionSource paused = new(TaskCreationOptions.RunContinuationsAsynchronously);

    #endregion

    #region Properties

    public IReadOnlyList<IReadOnlyList<SeenMessage>> Requests => [.. requests];

    /// <summary>The system instructions each call was given beside its messages, in the order of <see cref="Requests"/>.</summary>
    public IReadOnlyList<string?> Instructions => [.. instructions];

    /// <summary>The names of the tools each call was offered, in the order of <see cref="Requests"/>.</summary>
    public IReadOnlyList<IReadOnlyList<string>> Offered => [.. offered];

    /// <summary>Completes when a call reaches a <see cref="PauseOutput"/>.</summary>
    public Task Paused => paused.Task;

    #endregion

    #region Public Methods

    public IReadOnlyList<ModelOutput> NextTurn(IReadOnlyList<SeenMessage> request, string? instructionsGiven = null, IReadOnlyList<string>? toolsOffered = null)
    {
        requests.Enqueue(request);
        instructions.Enqueue(instructionsGiven);
        offered.Enqueue(toolsOffered ?? []);
        return remaining.TryDequeue(out var turn)
            ? turn
            : throw new InvalidOperationException($"The model was called {requests.Count} times; the script has fewer turns.");
    }

    public void SignalPaused() => paused.TrySetResult();

    /// <summary>Adds turns after the ones scripted so far, for a script that needs what a test made first, such as a bot's id.</summary>
    public ScriptedModel Then(params IReadOnlyList<ModelOutput>[] more)
    {
        foreach (var turn in more)
        {
            remaining.Enqueue(turn);
        }

        return this;
    }

    #endregion
}
