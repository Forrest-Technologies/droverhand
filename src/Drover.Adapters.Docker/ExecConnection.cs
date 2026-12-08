namespace Drover.Adapters.Docker;

/// <summary>
/// The raw stream of one started exec: what the process writes comes out of <see cref="Stream"/> in frames, and what is
/// written to it reaches the process's standard input until <see cref="CompleteWriting"/> closes that side.
/// </summary>
internal sealed class ExecConnection(Stream stream, Func<ValueTask> completeWriting) : IAsyncDisposable
{
    #region Properties

    public Stream Stream { get; } = stream;

    #endregion

    #region Public Methods

    /// <summary>Closes only the writing side, so the process sees the end of its input and can still answer.</summary>
    public ValueTask CompleteWriting() => completeWriting();

    public ValueTask DisposeAsync() => Stream.DisposeAsync();

    #endregion
}

/// <summary>
/// Starts an exec and hands back its raw stream. The engine hijacks the connection for this call and speaks no HTTP
/// after the headers, so an ordinary HTTP client cannot half-close it; the adapter's connector holds the socket itself.
/// Tests give another that serves recorded bytes.
/// </summary>
internal interface IExecConnector
{
    /// <summary>Sends the call (a POST to <paramref name="path"/> with the JSON <paramref name="body"/>) and returns its stream.</summary>
    Task<ExecConnection> Open(string path, ReadOnlyMemory<byte> body, CancellationToken cancellationToken);
}
