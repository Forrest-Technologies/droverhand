namespace Drover.ClaudeRunner;

/// <summary>
/// Starts the command line tool for one profile. The tool is started directly, with its arguments as a list and never
/// through a shell, and with an environment built from nothing: the profile's own folder as its home and
/// configuration folder, a fixed path, no browser, no automatic update, and only the proxy and certificate variables
/// the operator set for the runner. Nothing else the runner holds, its shared secret above all, reaches the tool.
/// </summary>
public sealed class ClaudeCli(IOptions<RunnerOptions> options, Profiles profiles, ILogger<ClaudeCli> logger)
{
    #region Private Fields

    /// <summary>How much of the installer's output is kept for the log when it fails.</summary>
    private const int InstallTailLength = 512;

    #endregion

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
            ["XDG_CACHE_HOME"] = workFolder,
            ["XDG_STATE_HOME"] = workFolder,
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

    /// <summary>
    /// The version the installed tool reports, or null when it is not there or does not answer. A file at the tool's
    /// path is not enough: an install stopped halfway can leave one that does not run.
    /// </summary>
    public async Task<string?> Version(CancellationToken cancellation)
    {
        var settings = options.Value;

        if (!File.Exists(settings.CliPath))
        {
            return null;
        }

        using var work = WorkFolder.Create(settings.WorkPath);
        var start = new ProcessStartInfo(settings.CliPath)
        {
            UseShellExecute = false,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            WorkingDirectory = work.Path,
        };
        start.ArgumentList.Add("--version");
        start.Environment.Clear();

        // The work folder as its home and configuration, so asking for the version writes nothing anywhere else.
        foreach (var (name, value) in EnvironmentFor(work.Path, work.Path, Environment.GetEnvironmentVariable))
        {
            start.Environment[name] = value;
        }

        await using var process = new ClaudeProcess(Launch(start), logger);
        process.Input.Close();
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        limit.CancelAfter(TimeSpan.FromSeconds(30));
        var lines = new BoundedLines(process.Output, 4 * 1024, 16 * 1024);
        var first = await lines.Next(limit.Token);

        while (await lines.Next(limit.Token) is not null)
        {
        }

        return await process.WaitForExit(limit.Token) == 0 && first?.Trim() is { Length: > 0 } version ? version : null;
    }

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

        return new ClaudeProcess(Launch(start), logger);
    }

    /// <summary>
    /// Runs the installer script to its end and returns its exit code and the last of what it printed, for the log.
    /// The script runs the provider's official installer with the tool's volume as its home, the same fixed path, the
    /// version the runner was given, and the proxy and certificate variables; nothing else of the runner's environment.
    /// </summary>
    public async Task<(int ExitCode, string Tail)> Install(CancellationToken cancellation)
    {
        var settings = options.Value;
        var start = new ProcessStartInfo(settings.InstallerPath)
        {
            UseShellExecute = false,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            WorkingDirectory = settings.InstallHome,
        };
        start.Environment.Clear();

        foreach (var (name, value) in EnvironmentFor(settings.InstallHome, settings.InstallHome, Environment.GetEnvironmentVariable))
        {
            start.Environment[name] = value;
        }

        start.Environment.Remove("CLAUDE_CONFIG_DIR");

        if (Environment.GetEnvironmentVariable(RunnerOptions.VersionVariable) is { Length: > 0 } version)
        {
            start.Environment[RunnerOptions.VersionVariable] = version;
        }

        Directory.CreateDirectory(settings.InstallHome);
        await using var process = new ClaudeProcess(Launch(start), logger);
        process.Input.Close();
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        limit.CancelAfter(settings.InstallTimeout);
        var lines = new BoundedLines(process.Output, 64 * 1024, 4 * 1024 * 1024);
        var tail = new StringBuilder();

        while (await lines.Next(limit.Token) is { } line)
        {
            tail.AppendLine(line);

            if (tail.Length > InstallTailLength)
            {
                tail.Remove(0, tail.Length - InstallTailLength);
            }
        }

        return (await process.WaitForExit(limit.Token), tail.ToString());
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

    #region Private Methods

    /// <summary>Starts a process, or throws <see cref="ToolNotStartedException"/> when it cannot be started at all.</summary>
    private static Process Launch(ProcessStartInfo start)
    {
        try
        {
            return Process.Start(start) ?? throw new ToolNotStartedException();
        }
        catch (Win32Exception)
        {
            throw new ToolNotStartedException();
        }
    }

    #endregion
}


/// <summary>The command line tool or its installer could not be started: missing, or not a program the runner may run.</summary>
public sealed class ToolNotStartedException() : Exception("The command line tool could not be started.");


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
