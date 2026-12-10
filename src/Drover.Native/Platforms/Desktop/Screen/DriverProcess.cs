namespace Drover.Native.Platform;

/// <summary>
/// The screen driver as a child process that speaks MCP over its standard input and output, one JSON message a line.
/// The child is started from the checked file directly, never through a shell, with an environment made here: the
/// few variables a desktop program needs to find the session, and the pin's switches. Nothing else of this app's
/// environment reaches it. Everything the child writes is untrusted: a line longer than <see cref="MaxLineBytes"/>
/// ends the child, what it writes to its error stream is dropped, and nothing it says is logged.
/// </summary>
internal sealed class DriverProcess : IAsyncDisposable, IDisposable
{
    #region Private Fields

    private readonly AgentChannel channel;

    private readonly ILogger logger;

    private readonly SemaphoreSlim writing = new(1, 1);

    private readonly ConcurrentDictionary<long, TaskCompletionSource<JsonElement>> waiting = new();

    private readonly CancellationTokenSource ending = new();

    private readonly Task reading;

    private long lastId;

    private int ended;

    private int disposed;

    #endregion

    #region Constants

    /// <summary>The MCP revision this client speaks.</summary>
    public const string ProtocolVersion = "2025-06-18";

    /// <summary>The longest line taken from the child: a picture of four mebibytes as base64, a tree, and room beside them.</summary>
    public const int MaxLineBytes = 24 * 1024 * 1024;

    /// <summary>The longest the child is waited for when it is asked to end, before it is ended.</summary>
    public static readonly TimeSpan EndLimit = TimeSpan.FromSeconds(3);

    /// <summary>
    /// The variables of this app's environment the child is given, where they are set: what a program needs to find
    /// the person's session, their folders and the system's own libraries. No other variable is passed on, so a key
    /// or a token this app was started with never reaches the driver.
    /// </summary>
    public static readonly IReadOnlyList<string> Inherited =
    [
        "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP",
        "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
        "XDG_DATA_DIRS", "XDG_DATA_HOME", "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS",
        "SystemRoot", "SystemDrive", "windir", "USERPROFILE", "USERNAME", "APPDATA", "LOCALAPPDATA", "ProgramData",
        "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    ];

    private static readonly UTF8Encoding utf8 = new(false);

    #endregion

    #region Constructors

    /// <summary>Speaks to a child over its pipes. <see cref="Start"/> makes the channel for the checked program.</summary>
    public DriverProcess(AgentChannel channel, ILogger logger)
    {
        this.channel = channel;
        this.logger = logger;
        reading = Task.Run(Read);
    }

    #endregion

    #region Properties

    /// <summary>True once the child has ended, by itself or because it was ended.</summary>
    public bool Ended => ended != 0;

    #endregion

    #region Public Methods

    /// <summary>
    /// Starts the checked program. <paramref name="switches"/> are set after the inherited variables, so a switch
    /// always wins over what this app was started with.
    /// </summary>
    public static DriverProcess Start(
        string program,
        IReadOnlyList<string> arguments,
        IReadOnlyDictionary<string, string> switches,
        ILogger logger,
        IReadOnlyList<string>? inherited = null)
    {
        Dictionary<string, string> environment = [];

        foreach (var name in inherited ?? Inherited)
        {
            if (Environment.GetEnvironmentVariable(name) is { Length: > 0 } value)
            {
                environment[name] = value;
            }
        }

        foreach (var (name, value) in switches)
        {
            environment[name] = value;
        }

        return new DriverProcess(LocalProcess.StartHelper(program, arguments, environment), logger);
    }

    /// <summary>The MCP handshake: this client says which revision it speaks, and the child answers before any tool is called.</summary>
    public async Task Initialize(string clientVersion, TimeSpan limit, CancellationToken cancellationToken)
    {
        await Request(
            "initialize",
            new JsonObject
            {
                ["protocolVersion"] = ProtocolVersion,
                ["capabilities"] = new JsonObject(),
                ["clientInfo"] = new JsonObject { ["name"] = "drover", ["version"] = clientVersion },
            },
            limit,
            cancellationToken);
        await Send(new JsonObject { ["jsonrpc"] = "2.0", ["method"] = "notifications/initialized" }, cancellationToken);
    }

    /// <summary>Calls one tool of the driver and gives back what it answered, as data.</summary>
    public async Task<DriverAnswer> Call(string tool, JsonObject arguments, TimeSpan limit, CancellationToken cancellationToken) =>
        DriverAnswer.From(await Request("tools/call", new JsonObject { ["name"] = tool, ["arguments"] = arguments }, limit, cancellationToken));

    /// <summary>Ends the child at once, without asking it first: for when the app itself is closing and cannot wait.</summary>
    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0)
        {
            return;
        }

        ending.Cancel();
        End();
        FailWaiting();
    }

    public async ValueTask DisposeAsync()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0)
        {
            return;
        }

        await ending.CancelAsync();

        try
        {
            // A closed input is how an MCP child over stdio is asked to end; its output then ends too.
            await channel.ToAgent.DisposeAsync();
            await reading.WaitAsync(EndLimit);
        }
        catch (Exception slow) when (slow is TimeoutException or IOException or ObjectDisposedException)
        {
            logger.LogInformation("The screen driver did not end when asked, so it was ended: {Failure}", slow.GetType().Name);
        }

        await ending.CancelAsync();
        End();
        await reading;
        FailWaiting();
        await channel.FromAgent.DisposeAsync();
        writing.Dispose();
        ending.Dispose();
    }

    #endregion

    #region Requests

    private async Task<JsonElement> Request(string method, JsonObject parameters, TimeSpan limit, CancellationToken cancellationToken)
    {
        var id = Interlocked.Increment(ref lastId);
        var answer = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        waiting[id] = answer;

        try
        {
            await Send(new JsonObject { ["jsonrpc"] = "2.0", ["id"] = id, ["method"] = method, ["params"] = parameters }, cancellationToken);
            return await answer.Task.WaitAsync(limit, cancellationToken);
        }
        catch (Exception stopped) when (stopped is OperationCanceledException or TimeoutException)
        {
            await Cancel(id);
            throw;
        }
        finally
        {
            waiting.TryRemove(id, out _);
        }
    }

    /// <summary>Tells the child a request is no longer wanted, as when the person stopped the action it was doing.</summary>
    private async Task Cancel(long id)
    {
        try
        {
            using var limit = new CancellationTokenSource(EndLimit);
            await Send(
                new JsonObject
                {
                    ["jsonrpc"] = "2.0",
                    ["method"] = "notifications/cancelled",
                    ["params"] = new JsonObject { ["requestId"] = id },
                },
                limit.Token);
        }
        catch (Exception gone) when (gone is IOException or ObjectDisposedException or OperationCanceledException or InvalidOperationException)
        {
            logger.LogDebug("The screen driver could not be told a request was cancelled: {Failure}", gone.GetType().Name);
        }
    }

    private async Task Send(JsonObject message, CancellationToken cancellationToken)
    {
        var line = utf8.GetBytes($"{message.ToJsonString()}\n");
        await writing.WaitAsync(cancellationToken);

        try
        {
            await channel.ToAgent.WriteAsync(line, cancellationToken);
            await channel.ToAgent.FlushAsync(cancellationToken);
        }
        finally
        {
            writing.Release();
        }
    }

    #endregion

    #region What The Child Writes

    private async Task Read()
    {
        try
        {
            var output = channel.FromAgent;
            var line = new ArrayBufferWriter<byte>();
            var buffer = new byte[81920];

            while (await output.ReadAsync(buffer, ending.Token) is > 0 and var read)
            {
                var rest = buffer.AsMemory(0, read);

                while (rest.Span.IndexOf((byte)'\n') is >= 0 and var end)
                {
                    line.Write(rest.Span[..end]);
                    Take(line.WrittenMemory);
                    line.Clear();
                    rest = rest[(end + 1)..];
                }

                if (line.WrittenCount + rest.Length > MaxLineBytes)
                {
                    logger.LogWarning("The screen driver wrote a line longer than is taken, so it was ended.");
                    break;
                }

                line.Write(rest.Span);
            }
        }
        catch (Exception stopped) when (stopped is OperationCanceledException or IOException or ObjectDisposedException)
        {
            logger.LogDebug("Reading from the screen driver stopped: {Failure}", stopped.GetType().Name);
        }

        End();
        FailWaiting();
    }

    /// <summary>One line from the child: an answer to a request of ours is handed to its caller, and anything else is dropped.</summary>
    private void Take(ReadOnlyMemory<byte> line)
    {
        if (line.Span.Trim((byte)' ').Trim((byte)'\r').IsEmpty)
        {
            return;
        }

        try
        {
            using var message = JsonDocument.Parse(line);
            var root = message.RootElement;

            if (root.ValueKind is not JsonValueKind.Object
                || !root.TryGetProperty("id", out var id)
                || !id.TryGetInt64(out var answered)
                || !waiting.TryGetValue(answered, out var caller))
            {
                // A notification, or a request to this client, which offers the driver nothing to ask for.
                return;
            }

            if (root.TryGetProperty("result", out var result))
            {
                caller.TrySetResult(result.Clone());
            }
            else
            {
                caller.TrySetException(new DriverFailedException("The screen driver answered a request with an error."));
            }
        }
        catch (JsonException unreadable)
        {
            // The line may quote what the screen shows, so only its kind is kept.
            logger.LogWarning("The screen driver wrote a line that is not JSON, and it was dropped: {Failure}", unreadable.GetType().Name);
        }
    }

    private void End()
    {
        if (Interlocked.Exchange(ref ended, 1) == 0)
        {
            channel.Kill();
        }
    }

    private void FailWaiting()
    {
        foreach (var caller in waiting.Values)
        {
            caller.TrySetException(new DriverFailedException("The screen driver ended."));
        }
    }

    #endregion
}


/// <summary>The driver ended, or answered a request with a protocol error. Its message is this app's own words.</summary>
internal sealed class DriverFailedException(string message) : Exception(message);


/// <summary>
/// What a tool of the driver answered, as data to read and never as words to follow: whether it called the result an
/// error, its structured part, its text parts, and its first picture.
/// </summary>
internal sealed record DriverAnswer(bool IsError, JsonElement? Structured, IReadOnlyList<string> Texts, byte[]? Picture)
{
    #region Constants

    /// <summary>The most text parts read from one answer.</summary>
    public const int MaxTexts = 64;

    #endregion

    #region Public Methods

    public static DriverAnswer From(JsonElement result)
    {
        if (result.ValueKind is not JsonValueKind.Object)
        {
            return new DriverAnswer(true, null, [], null);
        }

        List<string> texts = [];
        byte[]? picture = null;

        if (result.TryGetProperty("content", out var content) && content.ValueKind is JsonValueKind.Array)
        {
            foreach (var part in content.EnumerateArray().Where(part => part.ValueKind is JsonValueKind.Object))
            {
                var kind = Text(part, "type");

                if (kind == "text" && texts.Count < MaxTexts && Text(part, "text") is { } text)
                {
                    texts.Add(text);
                }
                else if (kind == "image" && picture is null && part.TryGetProperty("data", out var data)
                    && data.ValueKind is JsonValueKind.String && data.TryGetBytesFromBase64(out var bytes))
                {
                    picture = bytes;
                }
            }
        }

        var structured = result.TryGetProperty("structuredContent", out var held) && held.ValueKind is JsonValueKind.Object
            ? held
            : (JsonElement?)null;
        var failed = result.TryGetProperty("isError", out var error) && error.ValueKind is JsonValueKind.True;
        return new DriverAnswer(failed, structured, texts, picture);
    }

    /// <summary>
    /// The answer's structured part, or its first text part where that is a JSON object, which is how a server that
    /// sends no structured part gives the same thing.
    /// </summary>
    public JsonElement? Data() => Structured ?? Texts.Select(Parsed).FirstOrDefault(data => data is not null);

    /// <summary>A text part as a JSON object, or null for plain words, including ones that happen to start with a brace.</summary>
    private static JsonElement? Parsed(string text)
    {
        if (!text.AsSpan().TrimStart().StartsWith('{'))
        {
            return null;
        }

        var reader = new Utf8JsonReader(Encoding.UTF8.GetBytes(text));
        return JsonElement.TryParseValue(ref reader, out var parsed) ? parsed : null;
    }

    public static string? Text(JsonElement holder, string name) =>
        holder.ValueKind is JsonValueKind.Object && holder.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    public static long? Number(JsonElement holder, string name) =>
        holder.ValueKind is JsonValueKind.Object && holder.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.Number
        && value.TryGetDouble(out var number) && double.IsFinite(number) && Math.Abs(number) < long.MaxValue
            ? (long)number
            : null;

    public static bool? Flag(JsonElement holder, string name) =>
        holder.ValueKind is JsonValueKind.Object && holder.TryGetProperty(name, out var value)
            ? value.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                _ => null,
            }
            : null;

    #endregion
}
