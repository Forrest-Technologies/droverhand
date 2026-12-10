namespace Drover.Connector;

/// <summary>The agent broke the protocol or went away: the job fails with <see cref="Exception.Message"/>.</summary>
public sealed class AcpFailedException(string sentence) : Exception(sentence);

/// <summary>The agent answered a request with a JSON-RPC error.</summary>
public sealed class AcpErrorException(int code, string sentence) : Exception(sentence)
{
    #region Properties

    public int Code { get; } = code;

    #endregion
}

/// <summary>
/// One JSON-RPC 2.0 connection to an agent program over its standard streams, one JSON message per line, the way
/// the Agent Client Protocol frames it. It answers every request from the agent it does not handle with -32601. A
/// line over one mebibyte, or one that is not a JSON-RPC message, kills the agent and fails everything waiting.
/// </summary>
public sealed class AcpConnection : IAsyncDisposable
{
    #region Private Fields

    private readonly AgentChannel channel;

    private readonly ILogger logger;

    private readonly SemaphoreSlim writing = new(1, 1);

    private readonly Dictionary<long, TaskCompletionSource<JsonElement>> pending = [];

    private readonly Lock gate = new();

    private readonly Task reading;

    private long nextId;

    private string? failure;

    #endregion

    #region Constants

    public const int MaxLineBytes = 1024 * 1024;

    public const int MethodNotFound = -32601;

    public const string InvalidSentence = "The agent sent something that is not ACP, so it was stopped.";

    public const string TooLongSentence = "The agent sent a message longer than one mebibyte, so it was stopped.";

    public const string GoneSentence = "The agent stopped before it answered.";

    #endregion

    #region Constructors

    /// <summary>Starts reading what the agent sends.</summary>
    public AcpConnection(AgentChannel channel, ILogger logger)
    {
        this.channel = channel;
        this.logger = logger;
        reading = Task.Run(Read);
    }

    #endregion

    #region Properties

    /// <summary>Receives each notification the agent sends: its method and its params.</summary>
    public Func<string, JsonElement, Task>? Notified { get; set; }

    /// <summary>
    /// Answers a request from the agent: given its method and params, returns the result, or null when the client
    /// does not offer that method.
    /// </summary>
    public Func<string, JsonElement, Task<object?>>? Requested { get; set; }

    #endregion

    #region Public Methods

    /// <summary>Sends a request and waits for its answer. An error answer throws <see cref="AcpErrorException"/>.</summary>
    public async Task<JsonElement> Request(string method, object parameters, CancellationToken cancellationToken)
    {
        var answer = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        long id;

        lock (gate)
        {
            if (failure is not null)
            {
                throw new AcpFailedException(failure);
            }

            id = ++nextId;
            pending[id] = answer;
        }

        await Write(new { jsonrpc = "2.0", id, method, @params = parameters }, cancellationToken);
        return await answer.Task.WaitAsync(cancellationToken);
    }

    /// <summary>Sends a notification, which has no answer.</summary>
    public Task Notify(string method, object parameters, CancellationToken cancellationToken) =>
        Write(new { jsonrpc = "2.0", method, @params = parameters }, cancellationToken);

    /// <summary>Stops the agent and everything it started, and fails what still waits with <paramref name="sentence"/>.</summary>
    public void Stop(string sentence = GoneSentence)
    {
        List<TaskCompletionSource<JsonElement>> waiting;

        lock (gate)
        {
            failure ??= sentence;
            waiting = [.. pending.Values];
            pending.Clear();
        }

        channel.Kill();

        foreach (var answer in waiting)
        {
            answer.TrySetException(new AcpFailedException(failure));
        }
    }

    public async ValueTask DisposeAsync()
    {
        Stop();
        await reading.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        writing.Dispose();
    }

    #endregion

    #region Private Methods

    private async Task Write(object message, CancellationToken cancellationToken)
    {
        var line = JsonSerializer.SerializeToUtf8Bytes(message);
        await writing.WaitAsync(cancellationToken);

        try
        {
            await channel.ToAgent.WriteAsync(line, cancellationToken);
            await channel.ToAgent.WriteAsync("\n"u8.ToArray(), cancellationToken);
            await channel.ToAgent.FlushAsync(cancellationToken);
        }
        catch (Exception exception) when (exception is IOException or ObjectDisposedException)
        {
            // The agent may have been stopped for a reason of its own a moment ago (a line that is not ACP), which is
            // why its input is closed. That reason is the one to say, never the exception's own words.
            logger.LogInformation(exception, "The agent's input closed.");
            Stop();
            throw new AcpFailedException(Failure());
        }
        finally
        {
            writing.Release();
        }
    }

    private string Failure()
    {
        lock (gate)
        {
            return failure ?? GoneSentence;
        }
    }

    private async Task Read()
    {
        var buffer = new byte[64 * 1024];
        var line = new MemoryStream();

        try
        {
            int read;

            while ((read = await channel.FromAgent.ReadAsync(buffer)) > 0)
            {
                var start = 0;

                for (var index = 0; index < read; index++)
                {
                    if (buffer[index] != (byte)'\n')
                    {
                        continue;
                    }

                    await line.WriteAsync(buffer.AsMemory(start, index - start));
                    start = index + 1;

                    if (!await Line(line))
                    {
                        return;
                    }

                    line.SetLength(0);
                }

                await line.WriteAsync(buffer.AsMemory(start, read - start));

                if (line.Length > MaxLineBytes)
                {
                    Stop(TooLongSentence);
                    return;
                }
            }
        }
        catch (Exception exception) when (exception is IOException or ObjectDisposedException)
        {
            logger.LogInformation(exception, "The agent's output closed.");
            Stop();
            return;
        }

        Stop();
    }

    /// <summary>Handles one line. False when the line broke the protocol and the agent was stopped.</summary>
    private async Task<bool> Line(MemoryStream line)
    {
        if (line.Length > MaxLineBytes)
        {
            Stop(TooLongSentence);
            return false;
        }

        var bytes = line.GetBuffer().AsMemory(0, (int)line.Length);

        if (bytes.Span.Trim((byte)'\r').IsEmpty)
        {
            return true;
        }

        JsonElement message;

        try
        {
            message = JsonElement.Parse(bytes.Span);
        }
        catch (JsonException exception)
        {
            logger.LogWarning(exception, "The agent sent a line that is not JSON.");
            Stop(InvalidSentence);
            return false;
        }

        if (message.ValueKind is not JsonValueKind.Object)
        {
            Stop(InvalidSentence);
            return false;
        }

        var hasMethod = message.TryGetProperty("method", out var method) && method.ValueKind is JsonValueKind.String;
        var hasId = message.TryGetProperty("id", out var id) && id.ValueKind is JsonValueKind.Number or JsonValueKind.String;
        var parameters = message.TryGetProperty("params", out var found) ? found : default;

        if (hasMethod && hasId)
        {
            _ = Answer(id, method.GetString()!, parameters);
            return true;
        }

        if (hasMethod)
        {
            if (Notified is { } notified)
            {
                await notified(method.GetString()!, parameters);
            }

            return true;
        }

        if (hasId && id.ValueKind is JsonValueKind.Number && id.TryGetInt64(out var number))
        {
            TaskCompletionSource<JsonElement>? answer;

            lock (gate)
            {
                pending.Remove(number, out answer);
            }

            if (message.TryGetProperty("error", out var error) && error.ValueKind is JsonValueKind.Object)
            {
                var code = error.TryGetProperty("code", out var value) && value.TryGetInt32(out var parsed) ? parsed : 0;
                var text = error.TryGetProperty("message", out var said) && said.ValueKind is JsonValueKind.String ? said.GetString() : null;
                answer?.TrySetException(new AcpErrorException(code, text ?? $"The agent answered with error {code}."));
            }
            else
            {
                answer?.TrySetResult(message.TryGetProperty("result", out var result) ? result : default);
            }

            return true;
        }

        Stop(InvalidSentence);
        return false;
    }

    private async Task Answer(JsonElement id, string method, JsonElement parameters)
    {
        var handled = Requested is { } requested ? await requested(method, parameters) : null;

        try
        {
            await Write(
                handled is null
                    ? (object)new { jsonrpc = "2.0", id, error = new { code = MethodNotFound, message = $"{method} is not offered by this client." } }
                    : new { jsonrpc = "2.0", id, result = handled },
                CancellationToken.None);
        }
        catch (AcpFailedException exception)
        {
            logger.LogInformation(exception, "The agent went away before it was answered.");
        }
    }

    #endregion
}
