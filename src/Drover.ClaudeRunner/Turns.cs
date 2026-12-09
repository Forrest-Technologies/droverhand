namespace Drover.ClaudeRunner;

/// <summary>
/// One model turn in a profile. The tool is run in print mode with no built-in tools, no settings, no saved session,
/// one turn, and one tool server that only lists the turn's tools (<see cref="StubToolServer"/>). The person's message
/// goes in on standard input as one line and the tool's stream comes back line by line, filtered to what a model reply
/// is made of. The tool refuses any tool call itself; DroverHand reads the call from the stream and runs it under its
/// own rules. A profile runs a few turns at once and queues a few more for a short while; the runner as a whole runs
/// a bounded number. Removing a profile closes it first: no turn starts in it after that, those waiting are turned
/// away, those running are stopped, and the removal waits until the last has left.
/// </summary>
public sealed class Turns(IOptions<RunnerOptions> options, ClaudeCli cli, TimeProvider time, ILogger<Turns> logger) : IDisposable
{
    #region Private Fields

    /// <summary>The kinds of line a caller is sent. Everything else the tool prints stays in the runner.</summary>
    private static readonly HashSet<string> forwarded = ["stream_event", "rate_limit_event", "result"];

    private readonly SemaphoreSlim slots = new(options.Value.MostTurns, options.Value.MostTurns);

    private readonly ConcurrentDictionary<string, Lane> lanes = new(StringComparer.Ordinal);

    /// <summary>
    /// Profiles that were removed or are being removed. An id is never made again, so it stays here for the life of
    /// the runner: a few dozen bytes for each sign-out, and no turn can ever start in a removed profile.
    /// </summary>
    private readonly ConcurrentDictionary<string, byte> closed = new(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>
    /// A place for a turn of <paramref name="profile"/>: one of the profile's places, after a short wait in its queue
    /// when they are all taken, and one of the runner's. Busy when the queue is full, the wait ran out or the runner is
    /// at its limit; closed when the profile is being removed. The caller disposes the place when the turn ends.
    /// </summary>
    public async Task<TurnEntry> Enter(string profile, CancellationToken cancellation)
    {
        var settings = options.Value;

        if (closed.ContainsKey(profile))
        {
            return TurnEntry.Closed;
        }

        var lane = lanes.GetOrAdd(profile, _ => new Lane(settings.MostTurnsPerProfile));

        // Closing marks the profile before it looks for the lane, so a lane made in between is seen as closed here.
        if (closed.ContainsKey(profile) || lane.IsClosed)
        {
            return TurnEntry.Closed;
        }

        if (!lane.TryHold(settings.MostTurnsPerProfile + settings.MostQueuedPerProfile))
        {
            return TurnEntry.Busy;
        }

        bool inLane;

        try
        {
            using var wait = CancellationTokenSource.CreateLinkedTokenSource(cancellation, lane.Closing.Token);
            inLane = await lane.Slots.WaitAsync(settings.QueueWait, wait.Token);
        }
        catch (OperationCanceledException woken) when (!cancellation.IsCancellationRequested)
        {
            logger.LogDebug("A waiting turn was turned away because its profile is being removed: {Reason}", woken.GetType().Name);
            lane.Unhold();
            return TurnEntry.Closed;
        }
        catch (OperationCanceledException)
        {
            lane.Unhold();
            throw;
        }

        if (!inLane)
        {
            lane.Unhold();
            return TurnEntry.Busy;
        }

        if (lane.IsClosed || !slots.Wait(0, CancellationToken.None))
        {
            var wasClosed = lane.IsClosed;
            lane.Slots.Release();
            lane.Unhold();
            return wasClosed ? TurnEntry.Closed : TurnEntry.Busy;
        }

        var place = new TurnPlace(this, lane, cancellation);
        lane.Running[place] = 0;

        // Closing may have looked at the running turns just before this one was added.
        if (lane.IsClosed)
        {
            place.Dispose();
            return TurnEntry.Closed;
        }

        return new TurnEntry(place, false);
    }

    /// <summary>
    /// Closes a profile for removal: no turn starts in it after this, waiting turns are turned away, running turns are
    /// stopped, and this returns once the last of them has left, so its folder can then be removed.
    /// </summary>
    public async Task Close(string profile)
    {
        closed[profile] = 0;

        if (!lanes.TryGetValue(profile, out var lane))
        {
            return;
        }

        await lane.Closing.CancelAsync();
        var since = time.GetUtcNow();
        var warned = false;

        while (lane.Holding > 0)
        {
            foreach (var place in lane.Running.Keys)
            {
                place.Stop();
            }

            await Task.Delay(TimeSpan.FromMilliseconds(50), time);

            if (!warned && time.GetUtcNow() - since > TimeSpan.FromSeconds(15))
            {
                warned = true;
                logger.LogWarning("A removed profile's turns have not all ended after fifteen seconds; its folder waits for them");
            }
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

        /// <summary>Cancelled once, when the profile is being removed; it wakes turns waiting in the queue. Never disposed.</summary>
        public CancellationTokenSource Closing { get; } = new();

        public bool IsClosed => Closing.IsCancellationRequested;

        /// <summary>Turns running or waiting.</summary>
        public int Holding => Volatile.Read(ref holding);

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

    /// <summary>Stopping and giving back take this, so a place is never stopped after its source is disposed.</summary>
    private readonly Lock sync = new();

    private bool left;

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

    #region Public Methods

    /// <summary>Stops the turn in this place. Does nothing once the place has been given back.</summary>
    public void Stop()
    {
        lock (sync)
        {
            if (!left)
            {
                Cancel.Cancel();
            }
        }
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        lock (sync)
        {
            if (left)
            {
                return;
            }

            left = true;
            Cancel.Dispose();
        }

        turns.Leave(this);
        ended.TrySetResult();
    }

    #endregion
}


/// <summary>Whether a turn got a place: the place, or why not.</summary>
public sealed record TurnEntry(TurnPlace? Place, bool IsClosed)
{
    #region Properties

    public static TurnEntry Busy { get; } = new(null, false);

    public static TurnEntry Closed { get; } = new(null, true);

    #endregion
}
