namespace Drover.Adapters.LiveAvatars;

/// <summary>Selects pictures on the 90 kHz RTP clock without changing their presentation timestamps.</summary>
internal sealed class AvatarFrameCadence(int framesPerSecond)
{
    #region Private Fields

    private readonly int interval = 90_000 / framesPerSecond;

    private uint? last;

    private int remainder;

    #endregion

    #region Public Methods

    public bool Take(uint timestamp)
    {
        if (last is { } previous)
        {
            var elapsed = unchecked((int)(timestamp - previous));
            // Ignore duplicates and short reversals. Rebase on a provider clock restart or a long gap.
            if (elapsed > -90_000 && elapsed < 2 * interval)
            {
                if (elapsed < interval / 2 || elapsed + remainder < interval)
                {
                    return false;
                }

                // Carry fractional intervals forward. Starting each interval at the last selected picture
                // would halve a 30 fps stream when the requested rate is 25 fps.
                remainder = (elapsed + remainder - interval) % interval;
                last = timestamp;
                return true;
            }
        }

        remainder = 0;
        last = timestamp;
        return true;
    }

    #endregion
}
