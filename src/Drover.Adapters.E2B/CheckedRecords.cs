namespace Drover.Adapters.E2B;

/// <summary>Keeps recent provider-side ownership checks for short bursts of calls.</summary>
internal sealed class CheckedRecords(TimeProvider time)
{
    #region Private Fields

    private const int MaximumEntries = 1024;

    private static readonly TimeSpan freshFor = TimeSpan.FromSeconds(5);

    private readonly Dictionary<CheckedRecordKey, CheckedRecord> records = [];

    private readonly object gate = new();

    private long nextSequence;

    private long invalidationSequence;

    #endregion

    #region Public Methods

    public CheckedRecordLookup Get(SandboxHandle sandbox)
    {
        var key = CheckedRecordKey.From(sandbox);

        lock (gate)
        {
            if (!records.TryGetValue(key, out var record))
            {
                return new(null, invalidationSequence);
            }

            if (time.GetElapsedTime(record.CheckedAt, time.GetTimestamp()) < freshFor)
            {
                return new(record.State, invalidationSequence);
            }

            records.Remove(key);
            return new(null, invalidationSequence);
        }
    }

    public void Store(SandboxHandle sandbox, ProviderSandboxState state, long expectedInvalidationSequence)
    {
        var key = CheckedRecordKey.From(sandbox);

        lock (gate)
        {
            if (invalidationSequence != expectedInvalidationSequence)
            {
                return;
            }

            if (!records.ContainsKey(key) && records.Count >= MaximumEntries)
            {
                var oldest = records.MinBy(entry => entry.Value.Sequence).Key;
                records.Remove(oldest);
            }

            records[key] = new(state, time.GetTimestamp(), nextSequence++);
        }
    }

    public void UpdateState(SandboxHandle sandbox, ProviderSandboxState state, long expectedInvalidationSequence)
    {
        var key = CheckedRecordKey.From(sandbox);

        lock (gate)
        {
            if (invalidationSequence != expectedInvalidationSequence)
            {
                return;
            }

            if (records.TryGetValue(key, out var record))
            {
                records[key] = record with { State = state };
            }
        }
    }

    public void Forget(string sandboxId)
    {
        lock (gate)
        {
            invalidationSequence++;

            foreach (var key in records.Keys.Where(key => key.ProviderSandboxId == sandboxId).ToList())
            {
                records.Remove(key);
            }
        }
    }

    #endregion

    #region Records

    public readonly record struct CheckedRecordLookup(ProviderSandboxState? State, long InvalidationSequence);

    private sealed record CheckedRecordKey(string ProviderSandboxId, Guid SpaceId, Guid SharingGroupId)
    {
        public static CheckedRecordKey From(SandboxHandle sandbox) =>
            new(sandbox.ProviderSandboxId, sandbox.SpaceId, sandbox.SharingGroupId);
    }

    private sealed record CheckedRecord(ProviderSandboxState State, long CheckedAt, long Sequence);

    #endregion
}
