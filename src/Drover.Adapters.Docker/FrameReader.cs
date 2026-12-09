namespace Drover.Adapters.Docker;

/// <summary>One piece of a command's output: what the process wrote, and whether it wrote it to standard error.</summary>
internal readonly record struct OutputFrame(bool IsError, ReadOnlyMemory<byte> Data);

/// <summary>
/// Reads the engine's framed output: without a terminal each piece has an 8 byte header (stream type 1 for stdout or 2
/// for stderr, three zero bytes, a big-endian 32-bit length) and then the bytes. A frame longer than
/// <see cref="MaxFrameBytes"/> is refused, so a stream the adapter does not understand cannot make it read without end.
/// </summary>
internal sealed class FrameReader(Stream stream)
{
    #region Constants

    public const int MaxFrameBytes = 1024 * 1024;

    private const int HeaderBytes = 8;

    private const byte StdoutType = 1;

    private const byte StderrType = 2;

    #endregion

    #region Public Methods

    /// <summary>The next frame, or null when the stream ends between frames.</summary>
    public async ValueTask<OutputFrame?> Next(CancellationToken cancellationToken)
    {
        var header = new byte[HeaderBytes];

        if (await ReadOrEnd(header, cancellationToken) == 0)
        {
            return null;
        }

        var type = header[0];
        var length = BinaryPrimitives.ReadUInt32BigEndian(header.AsSpan(4));

        if (type is not (StdoutType or StderrType) || length > MaxFrameBytes)
        {
            throw DockerFailures.Malformed();
        }

        var data = new byte[length];
        await stream.ReadExactlyAsync(data, cancellationToken);

        return new OutputFrame(type == StderrType, data);
    }

    #endregion

    #region Private Methods

    /// <summary>Fills the buffer. Zero when the stream ended before its first byte; a stream cut inside a header is malformed.</summary>
    private async ValueTask<int> ReadOrEnd(byte[] buffer, CancellationToken cancellationToken)
    {
        var read = 0;

        while (read < buffer.Length)
        {
            var count = await stream.ReadAsync(buffer.AsMemory(read), cancellationToken);

            if (count == 0)
            {
                return read == 0 ? 0 : throw DockerFailures.Malformed();
            }

            read += count;
        }

        return read;
    }

    #endregion
}
