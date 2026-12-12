namespace Drover.Companion.Phone;

/// <summary>The origin of an Android touch, without its position or contents.</summary>
public readonly record struct PhoneTouch(int DeviceId, bool? IsVirtual, bool FromScreen)
{
    #region Private Fields

    private static readonly ScreenLimits limits = ScreenLimits.For("android");

    #endregion

    #region Properties

    // Android uses zero for nonphysical input and a virtual device for accessibility gestures.
    public bool IsPhysical => FromScreen && DeviceId > 0 && IsVirtual is false;

    #endregion

    #region Public Methods

    public void PauseIfNeeded(ScreenJobs? jobs, bool pauseOnTouch, Func<string?> foregroundApp)
    {
        if (!IsPhysical || !pauseOnTouch || jobs is not { Status: { Active: true, Paused: false } })
        {
            return;
        }

        if (limits.AppLimit(foregroundApp(), null) is ScreenAppLimit.Itself or ScreenAppLimit.System)
        {
            return;
        }

        jobs.Pause();
    }

    #endregion
}
