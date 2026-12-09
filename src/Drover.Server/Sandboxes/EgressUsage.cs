namespace Drover.Server.Sandboxes;

/// <summary>
/// What the egress proxy has let each sandbox do: the connections it holds open, and the bytes it moved in the last
/// hour, kept in one-minute buckets. Held in memory: a restart gives every sandbox a clean hour, and ends every
/// connection anyway.
/// </summary>
public sealed class EgressUsage(TimeProvider time)
{
    #region Private Fields

    private const int Buckets = 60;

    private readonly ConcurrentDictionary<Guid, Counter> counters = new();

    #endregion

    #region Public Methods

    /// <summary>Takes a connection slot, or returns false when the sandbox already holds <paramref name="limit"/> of them.</summary>
    public bool TryOpen(Guid sandboxId, int limit) => counters.GetOrAdd(sandboxId, _ => new Counter()).TryOpen(limit);

    public void Close(Guid sandboxId)
    {
        if (counters.TryGetValue(sandboxId, out var counter))
        {
            counter.Close();
        }
    }

    public void AddBytes(Guid sandboxId, long bytes) => counters.GetOrAdd(sandboxId, _ => new Counter()).Add(bytes, Minute());

    /// <summary>The bytes moved in the last hour.</summary>
    public long BytesInLastHour(Guid sandboxId) => counters.TryGetValue(sandboxId, out var counter) ? counter.Total(Minute()) : 0;

    /// <summary>Forgets sandboxes with nothing open and nothing moved in the last hour.</summary>
    public void Prune()
    {
        var minute = Minute();

        foreach (var (id, counter) in counters)
        {
            if (counter.IsIdle(minute))
            {
                counters.TryRemove(id, out _);
            }
        }
    }

    #endregion

    #region Private Methods

    private long Minute() => time.GetUtcNow().ToUnixTimeSeconds() / 60;

    #endregion

    #region Nested Types

    private sealed class Counter
    {
        #region Private Fields

        private readonly Lock gate = new();

        private readonly long[] minutes = new long[Buckets];

        private readonly long[] bytes = new long[Buckets];

        private int open;

        #endregion

        #region Public Methods

        public bool TryOpen(int limit)
        {
            lock (gate)
            {
                if (open >= limit)
                {
                    return false;
                }

                open++;
                return true;
            }
        }

        public void Close()
        {
            lock (gate)
            {
                open = Math.Max(0, open - 1);
            }
        }

        public void Add(long count, long minute)
        {
            lock (gate)
            {
                var slot = (int)(minute % Buckets);

                if (minutes[slot] != minute)
                {
                    minutes[slot] = minute;
                    bytes[slot] = 0;
                }

                bytes[slot] += count;
            }
        }

        public long Total(long minute)
        {
            lock (gate)
            {
                long total = 0;

                for (var slot = 0; slot < Buckets; slot++)
                {
                    if (minute - minutes[slot] is >= 0 and < Buckets)
                    {
                        total += bytes[slot];
                    }
                }

                return total;
            }
        }

        public bool IsIdle(long minute)
        {
            lock (gate)
            {
                return open == 0 && Total(minute) == 0;
            }
        }

        #endregion
    }

    #endregion
}
