namespace Drover.Companion.Phone;

/// <summary>
/// Tells the person's touch from a bot's. The companion is told that a touch began somewhere on the screen and
/// nothing more, and a bot's own taps and swipes arrive the same way. A touch that begins while a bot's gesture is
/// being sent, or just after one ended, is taken to be the bot's; every other touch is the person's.
/// </summary>
public sealed class TouchWatch(TimeProvider clock)
{
    #region Private Fields

    private readonly Lock gate = new();

    private int gestures;

    private DateTimeOffset? lastEnded;

    #endregion

    #region Constants

    /// <summary>How long after a bot's gesture ended a touch is still taken to be its own, arriving late.</summary>
    public static readonly TimeSpan Grace = TimeSpan.FromMilliseconds(250);

    #endregion

    #region Public Methods

    /// <summary>A bot's gesture is about to be sent.</summary>
    public void GestureBegins()
    {
        lock (gate)
        {
            gestures++;
        }
    }

    /// <summary>A bot's gesture finished, or was cancelled.</summary>
    public void GestureEnded()
    {
        lock (gate)
        {
            gestures = Math.Max(0, gestures - 1);
            lastEnded = clock.GetUtcNow();
        }
    }

    /// <summary>True when a touch that begins now is the person's.</summary>
    public bool IsThePersons()
    {
        lock (gate)
        {
            return gestures == 0 && (lastEnded is not { } ended || clock.GetUtcNow() - ended > Grace);
        }
    }

    #endregion
}
