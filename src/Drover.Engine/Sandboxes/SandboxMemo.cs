namespace Drover.Engine.Sandboxes;

internal sealed class SandboxMemo<T>(TimeProvider time, TimeSpan freshFor) where T : struct
{
    #region Private Fields

    private const int Capacity = 1024;

    private readonly Lock sync = new();

    private readonly Dictionary<(Guid SpaceId, Guid SandboxId), (T Value, long At)> entries = [];

    #endregion

    #region Public Methods

    public T? Find(Guid spaceId, Guid sandboxId)
    {
        lock (sync)
        {
            var key = (spaceId, sandboxId);
            if (!entries.TryGetValue(key, out var entry))
            {
                return null;
            }

            if (time.GetElapsedTime(entry.At) < freshFor)
            {
                return entry.Value;
            }

            entries.Remove(key);
            return null;
        }
    }

    public void Remember(Guid spaceId, Guid sandboxId, T value, long at)
    {
        lock (sync)
        {
            var key = (spaceId, sandboxId);
            if (entries.Count == Capacity && !entries.ContainsKey(key))
            {
                entries.Remove(entries.MinBy(entry => entry.Value.At).Key);
            }

            entries[key] = (value, at);
        }
    }

    public void Forget(Guid spaceId, Guid sandboxId)
    {
        lock (sync)
        {
            entries.Remove((spaceId, sandboxId));
        }
    }

    #endregion
}
