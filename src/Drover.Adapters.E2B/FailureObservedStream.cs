namespace Drover.Adapters.E2B;

/// <summary>Passes a response stream through and reports a read or disposal failure once.</summary>
internal sealed class FailureObservedStream(Stream inner, Action failed) : Stream
{
    #region Private Fields

    private int failureReported;

    private int innerDisposed;

    #endregion

    #region Properties

    public override bool CanRead => inner.CanRead;

    public override bool CanSeek => inner.CanSeek;

    public override bool CanWrite => inner.CanWrite;

    public override long Length => inner.Length;

    public override long Position
    {
        get => inner.Position;
        set => inner.Position = value;
    }

    #endregion

    #region Overrides

    public override int Read(byte[] buffer, int offset, int count) => Read(buffer.AsSpan(offset, count));

    public override int Read(Span<byte> buffer)
    {
        try
        {
            return inner.Read(buffer);
        }
        catch
        {
            ReportFailure();
            throw;
        }
    }

    public override async ValueTask<int> ReadAsync(
        Memory<byte> buffer,
        CancellationToken cancellationToken = default)
    {
        try
        {
            return await inner.ReadAsync(buffer, cancellationToken);
        }
        catch
        {
            ReportFailure();
            throw;
        }
    }

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

    public override void Flush() => inner.Flush();

    public override Task FlushAsync(CancellationToken cancellationToken) => inner.FlushAsync(cancellationToken);

    public override long Seek(long offset, SeekOrigin origin) => inner.Seek(offset, origin);

    public override void SetLength(long value) => inner.SetLength(value);

    public override void Write(byte[] buffer, int offset, int count) => inner.Write(buffer, offset, count);

    protected override void Dispose(bool disposing)
    {
        if (disposing && Interlocked.Exchange(ref innerDisposed, 1) == 0)
        {
            try
            {
                inner.Dispose();
            }
            catch
            {
                ReportFailure();
                throw;
            }
        }

        base.Dispose(disposing);
    }

    public override async ValueTask DisposeAsync()
    {
        try
        {
            if (Interlocked.Exchange(ref innerDisposed, 1) == 0)
            {
                await inner.DisposeAsync();
            }
        }
        catch
        {
            ReportFailure();
            throw;
        }
        finally
        {
            await base.DisposeAsync();
        }
    }

    #endregion

    #region Private Methods

    private void ReportFailure()
    {
        if (Interlocked.Exchange(ref failureReported, 1) == 0)
        {
            failed();
        }
    }

    #endregion
}
