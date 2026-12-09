namespace Drover.Adapters.Docker;

/// <summary>What to run in a container: the argument list, the folder and the environment, and whether input is sent.</summary>
internal sealed record ExecSpec(
    IReadOnlyList<string> Cmd,
    string? WorkingDir,
    IReadOnlyList<string> Env,
    bool Input);

/// <summary>How an exec ended.</summary>
internal readonly record struct ExecExit(int Code);

/// <summary>One started exec: write its input, read its output frames, then ask how it ended.</summary>
internal sealed class ExecChannel(string execId, int pid, ExecConnection connection, EngineClient engine) : IAsyncDisposable
{
    #region Private Fields

    private readonly FrameReader frames = new(connection.Stream);

    #endregion

    #region Constants

    /// <summary>After the stream ends the engine may need a moment to record the exit code.</summary>
    private const int ExitPolls = 40;

    private static readonly TimeSpan exitPollEvery = TimeSpan.FromMilliseconds(50);

    #endregion

    #region Properties

    public string ExecId { get; } = execId;

    /// <summary>The process id the engine reports for the exec. Positive once the exec has started.</summary>
    public int Pid { get; } = pid;

    #endregion

    #region Public Methods

    /// <summary>Writes the bytes to the process's standard input.</summary>
    public ValueTask Write(ReadOnlyMemory<byte> bytes, CancellationToken cancellationToken) =>
        connection.Stream.WriteAsync(bytes, cancellationToken);

    /// <summary>Copies a stream to the process's standard input.</summary>
    public Task Write(Stream content, CancellationToken cancellationToken) => content.CopyToAsync(connection.Stream, cancellationToken);

    /// <summary>Closes standard input, so a program reading it to the end sees the end.</summary>
    public ValueTask CompleteInput() => connection.CompleteWriting();

    public ValueTask<OutputFrame?> Next(CancellationToken cancellationToken) => frames.Next(cancellationToken);

    /// <summary>The exit code, once the output has ended.</summary>
    public async Task<ExecExit> Exit(CancellationToken cancellationToken)
    {
        for (var attempt = 0; attempt < ExitPolls; attempt++)
        {
            var reply = await engine.InspectExec(ExecId, cancellationToken);

            if (!reply.Running && reply.ExitCode is { } code)
            {
                return new ExecExit(code);
            }

            await Task.Delay(exitPollEvery, cancellationToken);
        }

        throw DockerFailures.Malformed();
    }

    public ValueTask DisposeAsync() => connection.DisposeAsync();

    #endregion
}

/// <summary>Makes and starts execs: create, open the stream, write nothing yet, and read the process id.</summary>
internal sealed class ExecRunner(EngineClient engine, IExecConnector connector)
{
    #region Public Methods

    public async Task<ExecChannel> Open(string container, ExecSpec spec, CancellationToken cancellationToken)
    {
        var request = new ExecCreateRequest(
            spec.Input,
            AttachStdout: true,
            AttachStderr: true,
            Tty: false,
            spec.WorkingDir,
            spec.Env,
            spec.Cmd);
        var execId = await engine.CreateExec(container, request, cancellationToken);
        var connection = await connector.Open(
            $"/exec/{Uri.EscapeDataString(execId)}/start",
            EngineClient.Serialize(new ExecStartRequest(Detach: false, Tty: false)),
            cancellationToken);

        try
        {
            var started = await engine.InspectExec(execId, cancellationToken);

            return new ExecChannel(execId, started.Pid, connection, engine);
        }
        catch
        {
            await connection.DisposeAsync();
            throw;
        }
    }

    #endregion
}
