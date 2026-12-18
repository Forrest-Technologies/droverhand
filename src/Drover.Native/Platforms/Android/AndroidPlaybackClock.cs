namespace Drover.Native.Platform;

/// <summary>
/// Maps Android's low-rate hardware presentation timestamps onto a current audible frame. The playback head remains
/// the fallback and upper bound while a route's hardware clock is unavailable or stabilizing.
/// </summary>
internal sealed class AndroidPlaybackClock(int sampleRate)
{
    #region Private Fields

    private const long NanosecondsPerSecond = 1_000_000_000;

    private const long StableQueryNanoseconds = 10 * NanosecondsPerSecond;

    private const long WarmupQueryNanoseconds = NanosecondsPerSecond / 10;

    private AndroidPlaybackTimestamp? anchor;

    private long burstStarted;

    private int underruns;

    private long lastFrames;

    private long nextTimestampQuery;

    private long? previousTimestampFrame;

    #endregion

    #region Public Methods

    public long Frames(
        long writtenFrames,
        uint playbackHead,
        long nowNanoseconds,
        bool timestampQueried,
        AndroidPlaybackTimestamp? timestamp)
    {
        // A read between Queue and the writer's first samples can still see the previous burst.
        // Leave the first timestamp query due until there is new playback to measure.
        if (writtenFrames <= lastFrames)
        {
            return lastFrames;
        }

        if (timestampQueried)
        {
            ObserveTimestamp(timestamp, writtenFrames, nowNanoseconds);
        }

        // A driver may still report the last frame before a pause. Give it one warm-up interval
        // to replace that sample, then fall back to the bounded head if the timestamp stays stale.
        if (anchor is { } old && old.Nanoseconds < burstStarted)
        {
            if (nowNanoseconds - burstStarted < WarmupQueryNanoseconds)
            {
                return lastFrames;
            }

            anchor = null;
            previousTimestampFrame = null;
        }

        var head = Extend(playbackHead, writtenFrames);
        var candidate = anchor is { } presentation
            ? Math.Min(Project(presentation, nowNanoseconds), head)
            : head;
        candidate = Math.Clamp(candidate, 0, writtenFrames);
        lastFrames = Math.Max(lastFrames, candidate);
        return lastFrames;
    }

    public void Reset()
    {
        lastFrames = 0;
        Restart(0);
    }

    public void Restart(long nowNanoseconds)
    {
        burstStarted = nowNanoseconds;
        anchor = null;
        nextTimestampQuery = 0;
        previousTimestampFrame = null;
    }

    public void ObserveUnderruns(int count, long nowNanoseconds)
    {
        if (count != underruns)
        {
            underruns = count;
            Restart(nowNanoseconds);
        }
    }

    public bool ShouldQueryTimestamp(long nowNanoseconds) => nowNanoseconds >= nextTimestampQuery;

    #endregion

    #region Private Methods

    private static long Extend(uint position, long writtenFrames)
    {
        var cycle = 1L << 32;
        var candidate = writtenFrames & ~(cycle - 1);
        candidate |= position;
        if (candidate <= writtenFrames)
        {
            return candidate;
        }

        // A blocking write can let the track consume a few frames before the writer records them. Treat that as
        // committed up to the known end. A much larger value belongs to the preceding 32-bit playback-head cycle.
        return candidate - writtenFrames < cycle / 2
            ? writtenFrames
            : Math.Max(0, candidate - cycle);
    }

    private long Project(AndroidPlaybackTimestamp presentation, long nowNanoseconds)
    {
        var elapsed = nowNanoseconds - presentation.Nanoseconds;
        var elapsedFrames = (long)(elapsed / (double)NanosecondsPerSecond * sampleRate);
        return presentation.Frame + elapsedFrames;
    }

    private void ObserveTimestamp(
        AndroidPlaybackTimestamp? timestamp,
        long writtenFrames,
        long nowNanoseconds)
    {
        var timestampStable = false;
        if (timestamp is { Nanoseconds: > 0 } observed)
        {
            var frame = Extend(unchecked((uint)observed.Frame), writtenFrames);
            timestampStable = observed.Nanoseconds >= burstStarted && previousTimestampFrame is { } previous && frame > previous;
            previousTimestampFrame = frame;
            anchor = new(frame, observed.Nanoseconds);
        }
        else
        {
            previousTimestampFrame = null;
            anchor = null;
        }

        nextTimestampQuery = nowNanoseconds
            + (timestampStable ? StableQueryNanoseconds : WarmupQueryNanoseconds);
    }

    #endregion
}


internal readonly record struct AndroidPlaybackTimestamp(long Frame, long Nanoseconds);
