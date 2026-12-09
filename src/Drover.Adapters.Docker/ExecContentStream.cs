namespace Drover.Adapters.Docker;

/// <summary>
/// A file's bytes as they arrive from <c>cat</c> in an exec. The first piece is already read, because only then is it
/// known that the file exists. When the output ends with a failing exit code the read fails, and closing the stream
/// early closes the exec's connection, which ends <c>cat</c>.
/// </summary>
internal sealed class ExecContentStream(ExecChannel channel, ReadOnlyMemory<byte> first) : Stream
{
    #region Private Fields

    private ReadOnlyMemory<byte> pending = first;

    private bool ended;

    #endregion

    #region Properties

    public override bool CanRead => true;

    public override bool CanSeek => false;

    public override bool CanWrite => false;

    public override long Length => throw new NotSupportedException();

    public override long Position
    {
        get => throw new NotSupportedException();
        set => throw new NotSupportedException();
    }

    #endregion

    #region Overrides

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        while (pending.IsEmpty && !ended)
        {
            await Refill(cancellationToken);
        }

        var count = Math.Min(buffer.Length, pending.Length);
        pending[..count].CopyTo(buffer);
        pending = pending[count..];

        return count;
    }

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

    public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    public override void Flush()
    {
    }

    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

    public override void SetLength(long value) => throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    public override async ValueTask DisposeAsync()
    {
        await channel.DisposeAsync();
        await base.DisposeAsync();
    }

    protected override void Dispose(bool disposing)
    {
        // The channel is released by DisposeAsync: nothing here may block on it.
        base.Dispose(disposing);
    }

    #endregion

    #region Private Methods

    private async Task Refill(CancellationToken cancellationToken)
    {
        try
        {
            while (await channel.Next(cancellationToken) is { } frame)
            {
                if (!frame.IsError && !frame.Data.IsEmpty)
                {
                    pending = frame.Data;

                    return;
                }
            }

            ended = true;

            if ((await channel.Exit(cancellationToken)).Code != 0)
            {
                throw new SandboxProviderException(SandboxFailure.Unavailable, "Reading the file failed part of the way.");
            }
        }
        catch (IOException)
        {
            throw new SandboxProviderException(SandboxFailure.Unavailable, "The connection to the sandbox ended while the file was read.");
        }
    }

    #endregion
}
