namespace Drover.Adapters.Docker;

/// <summary>
/// One command running in a container. It starts as the leader of its own session and records its pid under a token,
/// so the whole process group can be killed from a second exec when the caller stops reading, cancels, or the time
/// limit passes. A command that ends by itself is never killed.
/// </summary>
internal sealed class CommandRun : IAsyncDisposable
{
    #region Private Fields

    private static readonly TimeSpan killLimit = TimeSpan.FromSeconds(10);

    private static readonly TimeSpan endLimit = TimeSpan.FromSeconds(5);

    private readonly ExecRunner runner;

    private readonly string container;

    private readonly string token;

    private readonly ExecChannel channel;

    private readonly CancellationTokenSource deadline = new();

    private readonly ILogger logger;

    private Task input = Task.CompletedTask;

    private bool finished;

    #endregion

    #region Constructors

    private CommandRun(ExecRunner runner, string container, string token, ExecChannel channel, TimeSpan timeout, ILogger logger)
    {
        this.runner = runner;
        this.container = container;
        this.token = token;
        this.channel = channel;
        this.logger = logger;

        if (timeout > TimeSpan.Zero && timeout != Timeout.InfiniteTimeSpan)
        {
            deadline.CancelAfter(timeout);
        }
    }

    #endregion

    #region Properties

    public int Pid => channel.Pid;

    #endregion

    #region Public Methods

    public static async Task<CommandRun> Start(
        ExecRunner runner,
        string container,
        CommandRequest command,
        ILogger logger,
        CancellationToken cancellationToken)
    {
        var token = Guid.NewGuid().ToString("N");
        var spec = new ExecSpec(
            Scripts.Command(token, command),
            Paths.Resolve(command.WorkingDirectory),
            [.. command.Environment.Select(pair => $"{pair.Key}={pair.Value}")],
            Input: command.StandardInput.HasValue);
        var channel = await runner.Open(container, spec, cancellationToken);
        var run = new CommandRun(runner, container, token, channel, command.Timeout, logger);

        if (command.StandardInput is { } bytes)
        {
            run.input = run.SendInput(bytes);
        }

        return run;
    }

    /// <summary>The next piece of output; the exit when the output has ended; then null. Past the time limit the command is killed and this fails.</summary>
    public async Task<CommandOutput?> Next(CancellationToken cancellationToken)
    {
        if (finished)
        {
            return null;
        }

        try
        {
            using var linked = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, deadline.Token);

            if (await channel.Next(linked.Token) is { } frame)
            {
                return frame.IsError ? new CommandStderr(frame.Data) : new CommandStdout(frame.Data);
            }

            var exit = await channel.Exit(linked.Token);
            finished = true;

            return new CommandExited(exit.Code, null);
        }
        catch (OperationCanceledException) when (deadline.IsCancellationRequested && !cancellationToken.IsCancellationRequested)
        {
            await Stop();
            throw DockerFailures.TimedOut();
        }
        catch (IOException)
        {
            throw new SandboxProviderException(SandboxFailure.Unavailable, "The connection to the sandbox ended before the command did.");
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (!finished)
        {
            await Stop();
        }

        try
        {
            await input;
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException)
        {
            // The program ended without reading all of its input, which is its right.
        }
#pragma warning restore DRV0005

        deadline.Dispose();
        await channel.DisposeAsync();
    }

    #endregion

    #region Private Methods

    private async Task SendInput(ReadOnlyMemory<byte> bytes)
    {
        try
        {
            await channel.Write(bytes, CancellationToken.None);
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException)
        {
            // The program ended without reading all of its input, which is its right.
        }
#pragma warning restore DRV0005
        finally
        {
            await TryCompleteInput();
        }
    }

    private async Task TryCompleteInput()
    {
        try
        {
            await channel.CompleteInput();
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is IOException or SocketException or ObjectDisposedException)
        {
            // The stream is already closed.
        }
#pragma warning restore DRV0005
    }

    /// <summary>Kills the command's process group with a second exec, then waits for the first exec's output to end.</summary>
    private async Task Stop()
    {
        finished = true;

        try
        {
            using var limit = new CancellationTokenSource(killLimit);
            await using var kill = await runner.Open(container, new ExecSpec(Scripts.KillGroup(token), null, [], false), limit.Token);

            while (await kill.Next(limit.Token) is not null)
            {
            }
        }
        catch (Exception failure) when (failure is SandboxProviderException or IOException or OperationCanceledException)
        {
            logger.LogWarning("The command could not be stopped by killing its group: {Failure}", failure.GetType().Name);
        }

        try
        {
            using var limit = new CancellationTokenSource(endLimit);

            while (await channel.Next(limit.Token) is not null)
            {
            }
        }
#pragma warning disable DRV0005
        catch (Exception failure) when (failure is SandboxProviderException or IOException or OperationCanceledException)
        {
            // Whatever is left of the stream is closed when the connection is.
        }
#pragma warning restore DRV0005
    }

    #endregion
}

/// <summary>Where a path or a working directory is, in a sandbox whose home is <see cref="ContainerProfile.Home"/>.</summary>
internal static class Paths
{
    #region Public Methods

    /// <summary>The path as given when it is absolute, otherwise under the home folder. Null is the home folder.</summary>
    public static string Resolve(string? path) =>
        string.IsNullOrWhiteSpace(path)
            ? ContainerProfile.Home
            : path.StartsWith('/') ? path : $"{ContainerProfile.Home}/{path}";

    #endregion
}
