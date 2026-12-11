namespace Drover.Connector.Cli;

/// <summary>
/// <c>drover-connector https://drover.example ABCD-EFGH-JKLM</c>, run in the folder to share, pairs this computer and
/// offers that folder. Later starts need no arguments. <c>--folder path</c> offers another folder.
/// <c>--allow-routines</c> and <c>--allow-shared</c> are off unless given on that start. Ctrl+C stops it.
/// </summary>
public static class Program
{
    #region Constants

    private const string Usage = """
        Pair this computer, run in the folder to share:
          drover-connector <server address> <code> [--folder <path>]... [--name <name>]
        Start again later:
          drover-connector [--folder <path>]... [--agent <command>]... [--max-agents <n>]
                           [--allow-routines] [--allow-shared]

          --folder <path>     Offer another folder to the bots you allow.
          --agent <command>   An ACP agent program bots may prompt here, such as --agent "my-agent --acp".
                              It answers its own confirmations with yes, once each.
                              Known agents already on your PATH are offered without it.
          --max-agents <n>    Keep up to this many agent processes for this start. Defaults to 4.
          --name <name>       The name Drover shows for this computer (pairing only).
          --allow-routines    Let routines you set up use this computer while it runs.
          --allow-shared      Take work from conversations other people can write in.
        """;

    #endregion

    #region Public Methods

    public static async Task<int> Main(string[] args)
    {
        using var stop = new CancellationTokenSource();
        Console.CancelKeyPress += (_, press) =>
        {
            press.Cancel = true;
            stop.Cancel();
        };

        try
        {
            return await Run(CliArguments.Parse(args), Console.Out, Console.In, stop.Token);
        }
        catch (ConnectorRefusedException refusal)
        {
            return Fail(refusal.Message, 1);
        }
        catch (ConnectorRemovedException removed)
        {
            return Fail(removed.Message, 3);
        }
        catch (CliUsageException usage)
        {
            return Fail($"{usage.Message}{Environment.NewLine}{Environment.NewLine}{Usage}", 2);
        }
    }

    #endregion

    #region Private Methods

    private static int Fail(string sentence, int exitCode)
    {
        Console.Error.WriteLine(sentence);
        return exitCode;
    }

    private static async Task<int> Run(CliArguments arguments, TextWriter terminal, TextReader answers, CancellationToken cancellationToken)
    {
        var folder = ConfigFolder();
        var tokens = new FileTokenStore(Path.Combine(folder, "credential.json"));
        var settingsPath = Path.Combine(folder, "connector.json");
        var saved = await CliSettings.Load(settingsPath, cancellationToken);
        var folders = (saved?.Folders ?? [])
            .Concat(arguments.Code is null ? [] : [Directory.GetCurrentDirectory()])
            .Concat(arguments.Folders.Select(Path.GetFullPath))
            .Distinct(StringComparer.Ordinal)
            .ToList();
        var agentCommands = (saved?.Agents ?? []).Concat(arguments.Agents).Distinct(StringComparer.Ordinal).ToList();
        var agents = AgentRegistry.WithInstalled(AgentCommand.ParseAll(agentCommands));
        var guard = new FolderGuard(folders.Select(path => new ConnectorFolderItem(Path.GetFileName(path.TrimEnd(Path.DirectorySeparatorChar)), path)), folder);
        var address = arguments.Origin ?? saved?.Origin ?? throw new CliUsageException("This computer is not paired yet.");
        var (origin, refusal) = ConnectorHttp.Check(address);

        if (origin is null)
        {
            throw new ConnectorRefusedException(refusal!);
        }

        using var http = ConnectorHttp.Create(origin);
        using var api = new ConnectorApi(http, tokens, TimeProvider.System);
        await new CliSettings(origin.ToString(), [.. guard.Folders.Select(item => item.Path)], agentCommands).Save(settingsPath, cancellationToken);

        if (arguments.Code is { } code)
        {
            var paired = await ConnectorApi.Pair(http, tokens, code, arguments.Name ?? Environment.MachineName, Version(), cancellationToken);
            await terminal.WriteLineAsync($"Paired as \"{paired.ConnectorName}\" for {paired.AccountName} in {paired.SpaceName} at {origin.Host}.".AsMemory(), cancellationToken);
            await terminal.WriteLineAsync("Bots you allow there can run programs as you on this computer, and read and write in the offered folders.".AsMemory(), cancellationToken);
            await terminal.WriteAsync("Start the connector now? [y/N] ".AsMemory(), cancellationToken);

            if ((await answers.ReadLineAsync(cancellationToken))?.Trim().ToUpperInvariant() is not ("Y" or "YES"))
            {
                await api.RemoveSelf(cancellationToken);
                await terminal.WriteLineAsync("Not started. This computer was removed from Drover again.".AsMemory(), cancellationToken);
                return 0;
            }
        }

        var settings = new ConnectorSettings(
            guard.Folders,
            agents,
            Version(),
            arguments.AllowRoutines,
            arguments.AllowShared,
            Path.Combine(ConfigFolder(), "agent-sessions.json"),
            arguments.MaxAgents);
        using var loop = new ConnectorLoop(api, settings, guard, tokens, new TerminalLogger(terminal, TimeProvider.System));
        await terminal.WriteLineAsync($"Connected to {origin.Host}. Offering: {string.Join(", ", guard.Folders.Select(item => item.Path))}.{(agents.Count == 0 ? string.Empty : $" Agents: {string.Join(", ", agents.Select(agent => agent.Name))}.")} Ctrl+C stops it.".AsMemory(), cancellationToken);
        await loop.Run(cancellationToken);
        return 0;
    }

    /// <summary>The connector's own settings folder, which no job can reach.</summary>
    private static string ConfigFolder() =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData, Environment.SpecialFolderOption.Create), "drover-connector");

    private static string? Version() => typeof(Program).Assembly.GetName().Version?.ToString(3);

    #endregion
}
