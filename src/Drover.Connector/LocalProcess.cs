namespace Drover.Connector;

/// <summary>What a command did: its exit code, or none when it was stopped, and whether its time ran out.</summary>
public sealed record LocalProcessResult(int? ExitStatus, bool TimedOut);

/// <summary>
/// The pipes to an agent program the connector started: what it writes to it, what it reads from it, and how it
/// stops the program and everything it started.
/// </summary>
public sealed record AgentChannel(Stream ToAgent, Stream FromAgent, Action Kill);

/// <summary>
/// Starts a program on the person's own computer for a job, the one place the connector does. A command runs through
/// the platform's shell (<c>/bin/sh -c</c>, or PowerShell on Windows) with the command as one argument, stdin closed,
/// and its output streamed as it comes. A timeout or a cancel stops it and everything it started.
/// </summary>
public static class LocalProcess
{
    #region Private Fields

    /// <summary>Parts of a variable name that mark it as a secret a command a bot runs never gets.</summary>
    private static readonly string[] secretNameParts = ["TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "APIKEY"];

    #endregion

    #region Constants

    private const int ChunkCharacters = 4096;

    #endregion

    #region Properties

    /// <summary>The platform name a run result reports, so the bot knows which shell it wrote for.</summary>
    public static string Platform =>
        OperatingSystem.IsWindows() ? "windows"
        : OperatingSystem.IsMacOS() ? "macos"
        : OperatingSystem.IsAndroid() ? "android"
        : "linux";

    /// <summary>
    /// The session of the system this program runs in. On Windows, session 0 is where services run and has no desktop
    /// a person sees.
    /// </summary>
    public static int Session
    {
        get
        {
            using var self = Process.GetCurrentProcess();
            return self.SessionId;
        }
    }

    #endregion

    #region Public Methods

    /// <summary>Runs <paramref name="command"/> through the platform's shell in <paramref name="folder"/>.</summary>
    public static Task<LocalProcessResult> RunCommand(
        string command,
        string folder,
        TimeSpan timeout,
        Func<string, string, Task> output,
        CancellationToken cancellationToken) =>
        OperatingSystem.IsWindows()
            ? Run("powershell", ["-NoProfile", "-NonInteractive", "-Command", command], folder, timeout, output, cancellationToken)
            : Run("/bin/sh", ["-c", command], folder, timeout, output, cancellationToken);

    /// <summary>Runs <paramref name="program"/> with <paramref name="arguments"/>, started without a shell.</summary>
    public static async Task<LocalProcessResult> Run(
        string program,
        IReadOnlyList<string> arguments,
        string folder,
        TimeSpan timeout,
        Func<string, string, Task> output,
        CancellationToken cancellationToken)
    {
        var start = new ProcessStartInfo(program)
        {
            WorkingDirectory = folder,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        foreach (var name in start.Environment.Keys.Where(IsSecretName).ToList())
        {
            start.Environment.Remove(name);
        }

        using var process = Process.Start(start) ?? throw new ConnectorRefusedException($"{program} could not be started on this computer.");
        process.StandardInput.Close();

        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);

        if (timeout != Timeout.InfiniteTimeSpan)
        {
            limit.CancelAfter(timeout);
        }

        var gate = new SemaphoreSlim(1, 1);
        var reading = Task.WhenAll(
            Pump(process.StandardOutput, "stdout", output, gate),
            Pump(process.StandardError, "stderr", output, gate));

        // A program the command left running in the background can hold its output open after the command ends:
        // the time limit covers that wait too, and stopping the tree ends it.
        await process.WaitForExitAsync(limit.Token).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        await reading.WaitAsync(limit.Token).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);

        if (!limit.IsCancellationRequested)
        {
            return new LocalProcessResult(process.ExitCode, TimedOut: false);
        }

        process.Kill(entireProcessTree: true);
        await reading.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        cancellationToken.ThrowIfCancellationRequested();
        return new LocalProcessResult(null, TimedOut: true);
    }

    /// <summary>
    /// Whether a command a bot runs is started without the variable <paramref name="name"/>: a name holding TOKEN, SECRET,
    /// PASSWORD, PASSWD, CREDENTIAL or APIKEY, ending in _KEY, or starting with DROVER_, in any case. A key the person
    /// keeps in the shell's variables stays on the computer. An agent program keeps its variables, since it signs in with them.
    /// </summary>
    public static bool IsSecretName(string name) =>
        secretNameParts.Any(part => name.Contains(part, StringComparison.OrdinalIgnoreCase))
        || name.EndsWith("_KEY", StringComparison.OrdinalIgnoreCase)
        || name.StartsWith("DROVER_", StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// How an agent program starts: the program itself with its arguments, never through a shell, in
    /// <paramref name="folder"/>, its three standard streams redirected.
    /// </summary>
    public static ProcessStartInfo AgentStart(AgentCommand agent, string folder)
    {
        var start = new ProcessStartInfo(agent.Program)
        {
            WorkingDirectory = folder,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
        };

        foreach (var argument in agent.Arguments)
        {
            start.ArgumentList.Add(argument);
        }

        return start;
    }

    /// <summary>
    /// Starts <paramref name="agent"/> in <paramref name="folder"/> for the ACP client. Its stderr is read and dropped,
    /// so it never blocks and never leaves the computer. Kill stops its whole tree and releases the process.
    /// </summary>
    public static AgentChannel StartAgent(AgentCommand agent, string folder)
    {
        Process process;

        try
        {
            process = Process.Start(AgentStart(agent, folder)) ?? throw new ConnectorRefusedException($"{agent.Name} could not be started on this computer.");
        }
        catch (System.ComponentModel.Win32Exception exception)
        {
            throw new ConnectorRefusedException($"{agent.Name} could not be started on this computer: {exception.Message}");
        }

        _ = process.StandardError.BaseStream.CopyToAsync(Stream.Null);
        var killed = 0;
        return new AgentChannel(
            process.StandardInput.BaseStream,
            process.StandardOutput.BaseStream,
            () =>
            {
                if (Interlocked.Exchange(ref killed, 1) != 0)
                {
                    return;
                }

                process.Kill(entireProcessTree: true);
                process.Dispose();
            });
    }

    /// <summary>
    /// Starts a helper program the desktop app runs for the person, such as the screen driver, with its pipes. It is
    /// started without a shell and with exactly <paramref name="environment"/>: nothing of this program's own
    /// environment reaches it unless the caller put it there. Its stderr is read and dropped. Kill stops its whole
    /// tree and releases the process.
    /// </summary>
    public static AgentChannel StartHelper(string program, IReadOnlyList<string> arguments, IReadOnlyDictionary<string, string> environment)
    {
        var start = new ProcessStartInfo(program)
        {
            WorkingDirectory = Path.GetDirectoryName(Path.GetFullPath(program)),
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        start.Environment.Clear();

        foreach (var (name, value) in environment)
        {
            start.Environment[name] = value;
        }

        Process process;

        try
        {
            process = Process.Start(start) ?? throw new ConnectorRefusedException("The helper program could not be started on this computer.");
        }
        catch (System.ComponentModel.Win32Exception exception)
        {
            throw new ConnectorRefusedException($"The helper program could not be started on this computer: {exception.Message}");
        }

        _ = process.StandardError.BaseStream.CopyToAsync(Stream.Null);
        var killed = 0;
        return new AgentChannel(
            process.StandardInput.BaseStream,
            process.StandardOutput.BaseStream,
            () =>
            {
                if (Interlocked.Exchange(ref killed, 1) != 0)
                {
                    return;
                }

                process.Kill(entireProcessTree: true);
                process.Dispose();
            });
    }

    /// <summary>
    /// Starts a program the desktop app hands the person's session over to and does not wait for, such as the app
    /// itself when it starts again. It is started without a shell, with this program's own environment, and none of
    /// its pipes are kept.
    /// </summary>
    public static void StartDetached(string program, IReadOnlyList<string> arguments)
    {
        var start = new ProcessStartInfo(program) { UseShellExecute = false };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        try
        {
            using var started = Process.Start(start) ?? throw new ConnectorRefusedException($"{Path.GetFileName(program)} could not be started on this computer.");
        }
        catch (System.ComponentModel.Win32Exception exception)
        {
            throw new ConnectorRefusedException($"{Path.GetFileName(program)} could not be started on this computer: {exception.Message}");
        }
    }

    /// <summary>
    /// Runs a program the desktop app asks the system a question of, such as which app opens a link, and gives what it
    /// wrote to its output. It is started without a shell, with stdin closed, and stopped when it takes longer than
    /// <paramref name="limit"/>. Null when it is not there, fails, or does not finish in time. Only the kind of a
    /// failure is logged.
    /// </summary>
    public static async Task<string?> Output(string program, IReadOnlyList<string> arguments, TimeSpan limit, ILogger logger, CancellationToken cancellationToken)
    {
        var start = new ProcessStartInfo(program)
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
        };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        using var timed = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timed.CancelAfter(limit);

        try
        {
            using var process = Process.Start(start);

            if (process is null)
            {
                return null;
            }

            process.StandardInput.Close();
            _ = process.StandardError.BaseStream.CopyToAsync(Stream.Null, timed.Token);
            var written = await process.StandardOutput.ReadToEndAsync(timed.Token);
            await process.WaitForExitAsync(timed.Token);
            return process.ExitCode == 0 ? written : null;
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug("{Program} took too long to answer.", Path.GetFileName(program));
            return null;
        }
        catch (Exception failed) when (failed is System.ComponentModel.Win32Exception or InvalidOperationException or IOException)
        {
            logger.LogDebug("{Program} could not be asked: {Failure}", Path.GetFileName(program), failed.GetType().Name);
            return null;
        }
    }

    /// <summary>
    /// What the system calls the program a process runs: the name of its program file, with no folder. Null when the
    /// process ended or the system will not say.
    /// </summary>
    public static string? ProgramOf(int processId, ILogger logger)
    {
        try
        {
            using var owner = Process.GetProcessById(processId);
            return owner.ProcessName;
        }
        catch (Exception gone) when (gone is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
        {
            logger.LogDebug("The program of process {Process} could not be read: {Failure}", processId, gone.GetType().Name);
            return null;
        }
    }

    #endregion

    #region Private Methods

    private static async Task Pump(StreamReader reader, string stream, Func<string, string, Task> output, SemaphoreSlim gate)
    {
        var buffer = new char[ChunkCharacters];
        int read;

        while ((read = await reader.ReadAsync(buffer)) > 0)
        {
            await gate.WaitAsync();

            try
            {
                await output(stream, new string(buffer, 0, read));
            }
            finally
            {
                gate.Release();
            }
        }
    }

    #endregion
}
