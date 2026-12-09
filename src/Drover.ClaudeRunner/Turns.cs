namespace Drover.ClaudeRunner;

/// <summary>
/// One model turn in a profile. The tool is run in print mode with no built-in tools, no settings, no saved session,
/// one turn, and one tool server that only lists the turn's tools (<see cref="StubToolServer"/>). The person's message
/// goes in on standard input as one line and the tool's stream comes back line by line, filtered to what a model reply
/// is made of. The tool refuses any tool call itself; DroverHand reads the call from the stream and runs it under its
/// own rules. A profile runs a few turns at once and queues a few more for a short while; the runner as a whole runs
/// a bounded number. Removing a profile stops its turns first.
/// </summary>
public sealed class Turns(IOptions<RunnerOptions> options, ClaudeCli cli, ILogger<Turns> logger) : IDisposable
{
    #region Private Fields

    /// <summary>The kinds of line a caller is sent. Everything else the tool prints stays in the runner.</summary>
    private static readonly HashSet<string> forwarded = ["stream_event", "rate_limit_event", "result"];

    private readonly SemaphoreSlim slots = new(options.Value.MostTurns, options.Value.MostTurns);

    private readonly ConcurrentDictionary<string, Lane> lanes = new(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>
    /// A place for a turn of <paramref name="profile"/>: one of the profile's places, after a short wait in its queue
    /// when they are all taken, and one of the runner's. Null when the queue is full, the wait ran out or the runner is
    /// at its limit. The caller disposes the place when the turn ends.
    /// </summary>
    public async Task<TurnPlace?> Enter(string profile, CancellationToken cancellation)
    {
        var settings = options.Value;
        var lane = lanes.GetOrAdd(profile, _ => new Lane(settings.MostTurnsPerProfile));

        if (!lane.TryHold(settings.MostTurnsPerProfile + settings.MostQueuedPerProfile))
        {
            return null;
        }

        var inLane = false;

        try
        {
            inLane = await lane.Slots.WaitAsync(settings.QueueWait, cancellation);
        }
        catch (OperationCanceledException)
        {
            lane.Unhold();
            throw;
        }

        if (!inLane || !slots.Wait(0, CancellationToken.None))
        {
            if (inLane)
            {
                lane.Slots.Release();
            }

            lane.Unhold();
            return null;
        }

        var place = new TurnPlace(this, lane, cancellation);
        lane.Running[place] = 0;
        return place;
    }

    /// <summary>Stops every running turn of a profile and waits a short while for them to end.</summary>
    public async Task StopAll(string profile)
    {
        if (!lanes.TryGetValue(profile, out var lane))
        {
            return;
        }

        var running = lane.Running.Keys.ToList();

        foreach (var place in running)
        {
            await place.Cancel.CancelAsync();
        }

        try
        {
            await Task.WhenAll(running.Select(place => place.Ended)).WaitAsync(TimeSpan.FromSeconds(15));
        }
        catch (TimeoutException late)
        {
            logger.LogWarning(late, "A profile's turns did not end within fifteen seconds of being stopped");
        }

        lanes.TryRemove(profile, out _);
    }

    /// <summary>
    /// Runs one turn in its place and writes each line the caller is sent to <paramref name="output"/>. The tool is
    /// started before <paramref name="started"/> is called, so a tool that cannot start is a
    /// <see cref="ToolNotStartedException"/> before anything is sent.
    /// </summary>
    public async Task Run(TurnPlace place, string profile, TurnRequest request, Func<CancellationToken, Task> started, Stream output)
    {
        using var work = WorkFolder.Create(options.Value.WorkPath);
        var arguments = await Prepare(request, work.Path);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(place.Cancel.Token);
        limit.CancelAfter(options.Value.TurnTimeout);
        await using var process = cli.Start(profile, arguments, work.Path);
        await started(limit.Token);

        var line = new JsonObject
        {
            ["type"] = "user",
            ["message"] = new JsonObject { ["role"] = "user", ["content"] = request.Content.DeepClone() },
        };
        await process.Input.WriteAsync($"{line.ToJsonString()}\n".AsMemory(), limit.Token);
        await process.Input.FlushAsync(limit.Token);
        process.Input.Close();

        var lines = new BoundedLines(process.Output, options.Value.MostLineBytes, options.Value.MostOutputBytes);

        while (await lines.Next(limit.Token) is { } text)
        {
            if (Keep(text))
            {
                await output.WriteAsync(Encoding.UTF8.GetBytes($"{text}\n"), limit.Token);
                await output.FlushAsync(limit.Token);
            }
        }

        var exit = await process.WaitForExit(limit.Token);
        logger.LogDebug("A turn ended with exit code {ExitCode}", exit);
    }

    /// <summary>True for a line a caller is sent: part of the reply, a plan limit, the turn's result, or a failed reply.</summary>
    public static bool Keep(string line)
    {
        if (JsonLines.Read(line) is not JsonObject message || message["type"]?.GetValueKind() != JsonValueKind.String)
        {
            return false;
        }

        var type = message["type"]!.GetValue<string>();
        return forwarded.Contains(type) || (type == "assistant" && message["error"] is not null);
    }

    /// <summary>The tool's arguments for this turn, with the prompt and tool list written into the turn's own folder.</summary>
    public static async Task<List<string>> Prepare(TurnRequest request, string folder)
    {
        var systemFile = Path.Join(folder, "system.txt");
        var toolsFile = Path.Join(folder, "tools.json");
        var serversFile = Path.Join(folder, "servers.json");
        await File.WriteAllTextAsync(systemFile, request.System ?? string.Empty);
        await File.WriteAllTextAsync(toolsFile, request.Tools.ToJsonString());

        var servers = new JsonObject();

        if (request.Tools.Count > 0)
        {
            var (command, prefix) = StubCommand();
            var stubArguments = new JsonArray([.. prefix.Select(part => JsonValue.Create(part)), StubToolServer.Command, toolsFile]);
            servers[StubToolServer.ServerName] = new JsonObject { ["type"] = "stdio", ["command"] = command, ["args"] = stubArguments };
        }

        await File.WriteAllTextAsync(serversFile, new JsonObject { ["mcpServers"] = servers }.ToJsonString());

        return
        [
            "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--model", request.Model,
            "--tools", string.Empty,
            "--strict-mcp-config",
            "--mcp-config", serversFile,
            "--setting-sources", string.Empty,
            "--system-prompt-file", systemFile,
            "--no-session-persistence",
            "--max-turns", "1",
            "--disable-slash-commands",
        ];
    }

    #endregion

    #region Interface Implementations

    public void Dispose() => slots.Dispose();

    #endregion

    #region Internal Methods

    /// <summary>Gives back a place's share of the runner and of its profile.</summary>
    internal void Leave(TurnPlace place)
    {
        place.Lane.Running.TryRemove(place, out _);
        slots.Release();
        place.Lane.Slots.Release();
        place.Lane.Unhold();
    }

    #endregion

    #region Private Methods

    /// <summary>How the tool starts this same program as the tool server: the program itself, or the host and its file.</summary>
    private static (string Command, string[] Prefix) StubCommand()
    {
        var host = Environment.ProcessPath ?? throw new InvalidOperationException("The runner cannot find its own program.");
        var assembly = typeof(Turns).Assembly.Location;
        return Path.GetFileNameWithoutExtension(host) == "dotnet" ? (host, [assembly]) : (host, []);
    }

    #endregion

    #region Nested Types

    /// <summary>One profile's places: those running and those waiting are counted together.</summary>
    internal sealed class Lane(int places)
    {
        #region Private Fields

        private int holding;

        #endregion

        #region Properties

        public SemaphoreSlim Slots { get; } = new(places, places);

        public ConcurrentDictionary<TurnPlace, byte> Running { get; } = new();

        #endregion

        #region Public Methods

        /// <summary>Counts one more turn running or waiting, unless <paramref name="most"/> already are.</summary>
        public bool TryHold(int most)
        {
            if (Interlocked.Increment(ref holding) <= most)
            {
                return true;
            }

            Interlocked.Decrement(ref holding);
            return false;
        }

        public void Unhold() => Interlocked.Decrement(ref holding);

        #endregion
    }

    #endregion
}


/// <summary>One turn's place in the runner. Disposing it gives the place back, once.</summary>
public sealed class TurnPlace : IDisposable
{
    #region Private Fields

    private readonly Turns turns;

    private readonly TaskCompletionSource ended = new(TaskCreationOptions.RunContinuationsAsynchronously);

    private int left;

    #endregion

    #region Constructors

    internal TurnPlace(Turns turns, Turns.Lane lane, CancellationToken caller)
    {
        this.turns = turns;
        Lane = lane;
        Cancel = CancellationTokenSource.CreateLinkedTokenSource(caller);
    }

    #endregion

    #region Properties

    /// <summary>Fires when the caller goes away or the profile is removed.</summary>
    public CancellationTokenSource Cancel { get; }

    /// <summary>Completes when the place is given back.</summary>
    public Task Ended => ended.Task;

    internal Turns.Lane Lane { get; }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        if (Interlocked.Exchange(ref left, 1) == 1)
        {
            return;
        }

        turns.Leave(this);
        Cancel.Dispose();
        ended.TrySetResult();
    }

    #endregion
}
