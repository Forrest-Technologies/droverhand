namespace Drover.Adapters.Tests.Support;

/// <summary>An exec the adapter started, as the replay saw it.</summary>
public sealed record StartedExec(string Path, string Body, byte[] Input);

/// <summary>
/// Serves the recorded streams of a fixture instead of a socket. Each start call takes the first unused stream whose
/// path matches, and starting one releases the streams that were recorded as held open, which is what the kill exec
/// does to the process it kills.
/// </summary>
internal sealed class RecordedExecConnector(RecordedFixture fixture) : IExecConnector
{
    #region Private Fields

    private readonly List<RecordedExecOutput> unused = [.. fixture.Streams];

    private readonly List<Replay> open = [];

    private readonly List<(string Path, string Body, Replay Replay)> started = [];

    private readonly Lock gate = new();

    #endregion

    #region Public Methods

    /// <summary>The execs started so far, with what was written to each one's standard input.</summary>
    public IReadOnlyList<StartedExec> Started()
    {
        lock (gate)
        {
            return [.. started.Select(exec => new StartedExec(exec.Path, exec.Body, exec.Replay.Written()))];
        }
    }

    #endregion

    #region Interface Implementations

    public Task<ExecConnection> Open(string path, ReadOnlyMemory<byte> body, CancellationToken cancellationToken)
    {
        Replay replay;

        lock (gate)
        {
            var next = unused.FirstOrDefault(stream => path.EndsWith(stream.Path, StringComparison.Ordinal))
                ?? throw new InvalidOperationException($"The fixture has no stream for {path}.");
            unused.Remove(next);

            foreach (var earlier in open)
            {
                earlier.Release();
            }

            open.Clear();
            replay = new Replay(next);

            if (next.HoldsOpen)
            {
                open.Add(replay);
            }

            started.Add((path, Encoding.UTF8.GetString(body.Span), replay));
        }

        return Task.FromResult(new ExecConnection(replay, () => ValueTask.CompletedTask));
    }

    #endregion

    #region Replay Stream

    private sealed class Replay(RecordedExecOutput recorded) : Stream
    {
        #region Private Fields

        private readonly MemoryStream written = new();

        private readonly TaskCompletionSource released = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private int position;

        #endregion

        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => true;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Public Methods

        public byte[] Written() => written.ToArray();

        public void Release() => released.TrySetResult();

        #endregion

        #region Overrides

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (position >= recorded.Output.Length && recorded.HoldsOpen)
            {
                await released.Task.WaitAsync(cancellationToken);
            }

            var count = Math.Min(buffer.Length, recorded.Output.Length - position);
            recorded.Output.AsMemory(position, count).CopyTo(buffer);
            position += count;

            return count;
        }

        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            written.Write(buffer.Span);

            return ValueTask.CompletedTask;
        }

        public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            WriteAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => written.Write(buffer, offset, count);

        public override void Flush()
        {
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        #endregion
    }

    #endregion
}
