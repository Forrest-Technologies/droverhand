namespace Drover.ClaudeRunner;

/// <summary>
/// One model turn in a profile. The tool is run in print mode with no built-in tools, no settings, no saved session,
/// one turn, and one tool server that only lists the turn's tools (<see cref="StubToolServer"/>). The person's message
/// goes in on standard input as one line and the tool's stream comes back line by line, filtered to what a model reply
/// is made of. The tool refuses any tool call itself; DroverHand reads the call from the stream and runs it under its
/// own rules.
/// </summary>
public sealed class Turns(IOptions<RunnerOptions> options, ClaudeCli cli, ILogger<Turns> logger) : IDisposable
{
    #region Private Fields

    /// <summary>The kinds of line a caller is sent. Everything else the tool prints stays in the runner.</summary>
    private static readonly HashSet<string> forwarded = ["stream_event", "rate_limit_event", "result"];

    private readonly SemaphoreSlim slots = new(options.Value.MostTurns, options.Value.MostTurns);

    #endregion

    #region Public Methods

    /// <summary>True when a turn may start now. The caller must call <see cref="Release"/> once the turn has ended.</summary>
    public bool TryEnter() => slots.Wait(0);

    public void Release() => slots.Release();

    /// <summary>Runs one turn and writes each line the caller is sent to <paramref name="output"/>.</summary>
    public async Task Run(string profile, TurnRequest request, Stream output, CancellationToken cancellation)
    {
        using var work = WorkFolder.Create(options.Value.WorkPath);
        var arguments = await Prepare(request, work.Path);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        limit.CancelAfter(options.Value.TurnTimeout);
        await using var process = cli.Start(profile, arguments, work.Path);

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

    #region Private Methods

    /// <summary>How the tool starts this same program as the tool server: the program itself, or the host and its file.</summary>
    private static (string Command, string[] Prefix) StubCommand()
    {
        var host = Environment.ProcessPath ?? throw new InvalidOperationException("The runner cannot find its own program.");
        var assembly = typeof(Turns).Assembly.Location;
        return Path.GetFileNameWithoutExtension(host) == "dotnet" ? (host, [assembly]) : (host, []);
    }

    #endregion
}
