namespace Drover.ClaudeRunner;

/// <summary>
/// Starts the command line tool for one profile. The tool is started directly, with its arguments as a list and never
/// through a shell, and with an environment built from nothing: the profile's own folder as its home and
/// configuration folder, a fixed path, no browser, no automatic update, and only the proxy and certificate variables
/// the operator set for the runner. Nothing else the runner holds, its shared secret above all, reaches the tool.
/// </summary>
public sealed class ClaudeCli(IOptions<RunnerOptions> options, Profiles profiles, ILogger<ClaudeCli> logger)
{
    #region Public Methods

    /// <summary>The variables a child of a profile is started with, and no others.</summary>
    public static Dictionary<string, string> EnvironmentFor(string profileFolder, string workFolder, Func<string, string?> runnerVariable)
    {
        var environment = new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["PATH"] = "/usr/local/bin:/usr/bin:/bin",
            ["HOME"] = profileFolder,
            ["CLAUDE_CONFIG_DIR"] = profileFolder,
            ["TMPDIR"] = workFolder,
            ["LANG"] = "C.UTF-8",
            ["TERM"] = "dumb",
            ["BROWSER"] = "/usr/bin/false",
            ["DISABLE_AUTOUPDATER"] = "1",
        };

        foreach (var name in RunnerOptions.ForwardedVariables)
        {
            if (runnerVariable(name) is { Length: > 0 } value)
            {
                environment[name] = value;
            }
        }

        return environment;
    }

    /// <summary>True when the tool is where the installer leaves it.</summary>
    public bool IsInstalled() => File.Exists(options.Value.CliPath);

    /// <summary>Starts the tool for a profile with these arguments, in <paramref name="workFolder"/>.</summary>
    public ClaudeProcess Start(string profileId, IReadOnlyList<string> arguments, string workFolder)
    {
        var profileFolder = profiles.PathOf(profileId);
        var start = new ProcessStartInfo(options.Value.CliPath)
        {
            UseShellExecute = false,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            WorkingDirectory = workFolder,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        start.Environment.Clear();

        foreach (var (name, value) in EnvironmentFor(profileFolder, workFolder, Environment.GetEnvironmentVariable))
        {
            start.Environment[name] = value;
        }

        var process = Process.Start(start) ?? throw new InvalidOperationException("The command line tool did not start.");
        return new ClaudeProcess(process, logger);
    }

    /// <summary>Runs a short command for a profile to its end and returns its exit code and the start of its output.</summary>
    public async Task<(int ExitCode, string Output)> Run(string profileId, IReadOnlyList<string> arguments, CancellationToken cancellation)
    {
        using var work = WorkFolder.Create(options.Value.WorkPath);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        limit.CancelAfter(options.Value.CommandTimeout);
        await using var process = Start(profileId, arguments, work.Path);
        process.Input.Close();

        var output = new StringBuilder();
        var lines = new BoundedLines(process.Output, 64 * 1024, 256 * 1024);

        while (await lines.Next(limit.Token) is { } line)
        {
            output.AppendLine(line);
        }

        return (await process.WaitForExit(limit.Token), output.ToString());
    }

    #endregion
}


/// <summary>
/// One running tool. Its standard error is read and dropped, counting only its size, so the tool can never block on a
/// full pipe and nothing it says there is kept. Disposing it ends the tool and every process it started.
/// </summary>
public sealed class ClaudeProcess(Process process, ILogger logger) : IAsyncDisposable
{
    #region Private Fields

    private readonly Task<long> errorBytes = Drain(process.StandardError);

    #endregion

    #region Properties

    public StreamWriter Input => process.StandardInput;

    public StreamReader Output => process.StandardOutput;

    public bool HasExited => process.HasExited;

    public int ExitCode => process.ExitCode;

    #endregion

    #region Public Methods

    /// <summary>Waits for the tool to end by itself, or ends it when <paramref name="cancellation"/> fires first.</summary>
    public async Task<int> WaitForExit(CancellationToken cancellation)
    {
        try
        {
            await process.WaitForExitAsync(cancellation);
            return process.ExitCode;
        }
        catch (OperationCanceledException)
        {
            Kill();
            throw;
        }
    }

    /// <summary>Ends the tool and everything it started, if it is still running.</summary>
    public void Kill()
    {
        try
        {
            if (!process.HasExited)
            {
                process.Kill(entireProcessTree: true);
            }
        }
        catch (InvalidOperationException ended)
        {
            // It ended between the check and the kill.
            logger.LogDebug(ended, "The command line tool had already ended");
        }
    }

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync()
    {
        Kill();

        try
        {
            await process.WaitForExitAsync(CancellationToken.None).WaitAsync(TimeSpan.FromSeconds(10));
            logger.LogDebug("The command line tool wrote {ErrorBytes} bytes of errors", await errorBytes.WaitAsync(TimeSpan.FromSeconds(5)));
        }
        catch (TimeoutException late)
        {
            logger.LogWarning(late, "The command line tool did not end within ten seconds of being stopped");
        }

        process.Dispose();
    }

    #endregion

    #region Private Methods

    private static async Task<long> Drain(StreamReader errors)
    {
        var buffer = new char[4096];
        var total = 0L;

        while (await errors.ReadAsync(buffer) is var read and > 0)
        {
            total += read;
        }

        return total;
    }

    #endregion
}
