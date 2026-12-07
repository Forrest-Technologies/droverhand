namespace Drover.Ui.Components;

/// <summary>
/// The pictures read lately, kept so the same bot's head is read and decoded once however many places draw it. It
/// holds at most a number of pictures and a total weight (their pixels); past either, the one used longest ago goes.
/// </summary>
public sealed class PictureShelf<T>(int maxPictures, long maxWeight)
    where T : class
{
    #region Private Fields

    // Bounded by maxPictures: Keep drops the oldest before the count can pass it.
    private readonly Dictionary<string, LinkedListNode<Held>> held = [];

    private readonly LinkedList<Held> recent = new();

    private long weight;

    #endregion

    #region Properties

    public int Count => held.Count;

    public long Weight => weight;

    #endregion

    #region Public Methods

    /// <summary>The picture kept under the key, which then counts as just used. Null when it is not kept.</summary>
    public T? Find(string key)
    {
        if (!held.TryGetValue(key, out var node))
        {
            return null;
        }

        recent.Remove(node);
        recent.AddFirst(node);
        return node.Value.Picture;
    }

    /// <summary>Keeps the picture. One heavier than the whole shelf is not kept at all.</summary>
    public void Keep(string key, T picture, long pictureWeight)
    {
        Drop(key);
        if (pictureWeight > maxWeight || maxPictures <= 0)
        {
            return;
        }

        held[key] = recent.AddFirst(new Held(key, picture, pictureWeight));
        weight += pictureWeight;
        while (held.Count > maxPictures || weight > maxWeight)
        {
            Drop(recent.Last!.Value.Key);
        }
    }

    #endregion

    #region Private Methods

    private void Drop(string key)
    {
        if (held.Remove(key, out var node))
        {
            recent.Remove(node);
            weight -= node.Value.Weight;
        }
    }

    #endregion

    #region Nested Types

    private sealed record Held(string Key, T Picture, long Weight);

    #endregion
}
