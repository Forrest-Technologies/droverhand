namespace Drover.Connector.Tests;

/// <summary>
/// An ACP agent played by the test over in-process pipes, one JSON message per line. It answers <c>initialize</c> and
/// <c>session/new</c> itself, hands each <c>session/prompt</c> to <see cref="OnPrompt"/>, and records everything the
/// client sent. Killing it closes its pipes.
/// </summary>
public sealed class ScriptedAgent : IAsyncDisposable
{
    #region Private Fields

    private readonly TestPipe toAgent = new();

    private readonly TestPipe fromAgent = new();

    private readonly SemaphoreSlim writing = new(1, 1);

    private readonly ConcurrentDictionary<long, TaskCompletionSource<JsonElement>> answers = new();

    private readonly Task reading;

    private long nextId = 1000;

    #endregion

    #region Constructors

    public ScriptedAgent()
    {
        Channel = new AgentChannel(toAgent.Writer, fromAgent.Reader, Kill);
        reading = Task.Run(Read);
    }

    #endregion

    #region Properties

    public AgentChannel Channel { get; }

    /// <summary>The protocol version <c>initialize</c> answers with.</summary>
    public int Version { get; init; } = 1;

    /// <summary>Whether <c>initialize</c> advertises <c>loadSession</c>.</summary>
    public bool LoadSession { get; init; }

    /// <summary>The session ids <c>session/load</c> finds; any other id gets an error.</summary>
    public IReadOnlyList<string> Known { get; init; } = [];

    /// <summary>The id <c>session/new</c> answers with.</summary>
    public string SessionId { get; init; } = "s1";

    /// <summary>When set, <c>session/new</c> answers with this JSON-RPC error code.</summary>
    public int? NewSessionError { get; init; }

    /// <summary>Plays one prompt: given its params, returns the stop reason.</summary>
    public Func<ScriptedAgent, JsonElement, Task<string>> OnPrompt { get; set; } = (_, _) => Task.FromResult("end_turn");

    public ConcurrentQueue<JsonElement> Received { get; } = new();

    public TaskCompletionSource Prompted { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

    public TaskCompletionSource Cancelled { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

    public bool Killed { get; private set; }

    #endregion

    #region Public Methods

    public JsonElement Sent(string method) =>
        Received.First(message => message.TryGetProperty("method", out var name) && name.GetString() == method);

    public Task Update(object update) =>
        Send(new { jsonrpc = "2.0", method = "session/update", @params = new { sessionId = "s1", update } });

    public Task Message(string text) => Update(new { sessionUpdate = "agent_message_chunk", content = new { type = "text", text } });

    /// <summary>Sends a request to the client and waits for its answer: the whole response message.</summary>
    public async Task<JsonElement> Ask(string method, object parameters)
    {
        var id = Interlocked.Increment(ref nextId);
        var answer = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        answers[id] = answer;
        await Send(new { jsonrpc = "2.0", id, method, @params = parameters });
        return await answer.Task.WaitAsync(TimeSpan.FromSeconds(10));
    }

    public Task<JsonElement> AskPermission(params object[] options) =>
        Ask("session/request_permission", new { sessionId = "s1", toolCall = new { toolCallId = "c1", title = "Edit notes.md" }, options });

    public async Task Raw(byte[] bytes)
    {
        await writing.WaitAsync();

        try
        {
            await fromAgent.Writer.WriteAsync(bytes);
            await fromAgent.Writer.FlushAsync();
        }
        finally
        {
            writing.Release();
        }
    }

    public async ValueTask DisposeAsync()
    {
        Kill();
        await reading.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        writing.Dispose();
    }

    #endregion

    #region Private Methods

    private void Kill()
    {
        Killed = true;
        toAgent.Writer.Dispose();
        fromAgent.Writer.Dispose();
    }

    private Task Send(object message) => Raw([.. JsonSerializer.SerializeToUtf8Bytes(message), (byte)'\n']);

    private async Task Read()
    {
        using var reader = new StreamReader(toAgent.Reader, Encoding.UTF8);

        while (await reader.ReadLineAsync() is { } line)
        {
            var message = JsonElement.Parse(line);
            Received.Enqueue(message);
            _ = Handle(message);
        }
    }

    private async Task Handle(JsonElement message)
    {
        var hasId = message.TryGetProperty("id", out var id);

        if (!message.TryGetProperty("method", out var method))
        {
            if (hasId && answers.TryRemove(id.GetInt64(), out var answer))
            {
                answer.TrySetResult(message);
            }

            return;
        }

        var parameters = message.GetProperty("params");

        switch (method.GetString())
        {
            case "initialize":
                await Send(new { jsonrpc = "2.0", id, result = new { protocolVersion = Version, agentCapabilities = new { loadSession = LoadSession }, authMethods = Array.Empty<object>() } });
                break;
            case "session/new" when NewSessionError is { } code:
                await Send(new { jsonrpc = "2.0", id, error = new { code, message = "Authentication required" } });
                break;
            case "session/new":
                await Send(new { jsonrpc = "2.0", id, result = new { sessionId = SessionId } });
                break;
            case "session/load" when Known.Contains(parameters.GetProperty("sessionId").GetString()):
                await Message("replayed from the earlier conversation");
                await Send(new { jsonrpc = "2.0", id, result = new { } });
                break;
            case "session/load":
                await Send(new { jsonrpc = "2.0", id, error = new { code = -32002, message = "Session not found" } });
                break;
            case "session/prompt":
                Prompted.TrySetResult();
                var reason = await OnPrompt(this, parameters);
                await Send(new { jsonrpc = "2.0", id, result = new { stopReason = reason } });
                break;
            case "session/cancel":
                Cancelled.TrySetResult();
                break;
            default:
                break;
        }
    }

    #endregion
}


/// <summary>A one-way in-process pipe: what is written to <see cref="Writer"/> is read from <see cref="Reader"/>.</summary>
public sealed class TestPipe
{
    #region Constructors

    public TestPipe()
    {
        var server = new System.IO.Pipes.AnonymousPipeServerStream(System.IO.Pipes.PipeDirection.Out);
        Writer = server;
        Reader = new System.IO.Pipes.AnonymousPipeClientStream(System.IO.Pipes.PipeDirection.In, server.ClientSafePipeHandle);
    }

    #endregion

    #region Properties

    public Stream Writer { get; }

    public Stream Reader { get; }

    #endregion
}
