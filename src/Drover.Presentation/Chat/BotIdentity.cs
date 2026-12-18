namespace Drover.Ui.Chat;

/// <summary>
/// The parts of a bot's look that follow from its id, so the same bot looks the same on every device.
/// </summary>
public static class BotIdentity
{
    #region Public Methods

    /// <summary>
    /// Character recipe v1. Keep all the seed bits until drawing. The rail and portrait fold the same value
    /// into twelve colors. Hash the ordered bytes so renames, filtering and device restarts cannot change a face.
    /// </summary>
    public static int Hue(Guid botId)
    {
        Span<byte> bytes = stackalloc byte[16];
        botId.TryWriteBytes(bytes);
        var hash = 2166136261u;
        foreach (var part in bytes)
        {
            hash = (hash ^ part) * 16777619;
        }

        return (int)(hash & int.MaxValue);
    }

    #endregion
}
