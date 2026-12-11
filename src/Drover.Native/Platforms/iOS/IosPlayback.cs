namespace Drover.Native.Platform;

/// <summary>
/// The source node pulls mono samples at the requested rate. Delay the speech count by the output route's
/// presentation latency. Silence that fills a short read must never advance the avatar's speech clock.
/// </summary>
internal sealed class IosPlayback(int rate)
{
    #region Private Fields

    private readonly Lock gate = new();

    private readonly Queue<float[]> chunks = [];

    private int offset;

    private long played;

    private int pending;

    private bool[] inFlight = [];

    private int cursor;

    #endregion

    #region Properties

    public int PlayedMilliseconds => (int)(Interlocked.Read(ref played) * 1000 / rate);

    public bool IsPlaying => Volatile.Read(ref pending) > 0;

    #endregion

    #region Public Methods

    public void SetLatency(double seconds)
    {
        var delay = new bool[(int)Math.Round(Math.Clamp(seconds, 0, 2) * rate)];
        lock (gate)
        {
            // Set before the first render. Always keep the queued samples when the engine starts.
            inFlight = delay;
            cursor = 0;
        }
    }

    public void Queue(ReadOnlySpan<byte> bytes)
    {
        var samples = new float[bytes.Length / PcmAudio.BytesPerSample];
        if (samples.Length == 0)
        {
            return;
        }

        for (var i = 0; i < samples.Length; i++)
        {
            samples[i] = (short)(bytes[2 * i] | (bytes[2 * i + 1] << 8)) / 32768f;
        }

        lock (gate)
        {
            chunks.Enqueue(samples);
            pending += samples.Length;
        }
    }

    // Return true exactly once when the tail reaches the speaker. Never wait on the real-time thread.
    public bool Render(Span<float> destination)
    {
        destination.Clear();
        if (!gate.TryEnter())
        {
            return false;
        }

        try
        {
            if (pending == 0)
            {
                return false;
            }

            var written = 0;
            while (written < destination.Length && chunks.TryPeek(out var chunk))
            {
                var count = Math.Min(chunk.Length - offset, destination.Length - written);
                chunk.AsSpan(offset, count).CopyTo(destination[written..]);
                written += count;
                offset += count;
                if (offset == chunk.Length)
                {
                    chunks.Dequeue();
                    offset = 0;
                }
            }

            var audible = written;
            if (inFlight.Length > 0)
            {
                audible = 0;
                for (var i = 0; i < destination.Length; i++)
                {
                    audible += inFlight[cursor] ? 1 : 0;
                    inFlight[cursor] = i < written;
                    if (++cursor == inFlight.Length)
                    {
                        cursor = 0;
                    }
                }
            }

            Interlocked.Add(ref played, audible);
            pending -= audible;
            return pending == 0;
        }
        finally
        {
            gate.Exit();
        }
    }

    public void Flush()
    {
        lock (gate)
        {
            chunks.Clear();
            offset = 0;
            pending = 0;
            Array.Clear(inFlight);
            cursor = 0;
        }
    }

    #endregion
}
