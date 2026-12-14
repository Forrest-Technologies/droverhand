namespace Drover.Companion.Phone;

public enum CellularCheck
{
    Disabled,
    UnsupportedOS,
    UnsupportedHardware,
    AirplaneMode,
    SimUnavailable,
    DependencyNotVisible,
    VerificationRequired,
    Degraded,
}

public static class CellularGuide
{
    #region Public Methods

    public static CellularCheck Check(bool supportedOS, bool calling, bool airplaneMode, bool? readySim, bool managerVisible) =>
        (supportedOS, calling, airplaneMode, readySim, managerVisible) switch
        {
            (false, _, _, _, _) => CellularCheck.UnsupportedOS,
            (_, false, _, _, _) => CellularCheck.UnsupportedHardware,
            (_, _, true, _, _) => CellularCheck.AirplaneMode,
            (_, _, _, null, _) => CellularCheck.Degraded,
            (_, _, _, false, _) => CellularCheck.SimUnavailable,
            (_, _, _, _, false) => CellularCheck.DependencyNotVisible,
            _ => CellularCheck.VerificationRequired,
        };

    public static string Describe(CellularCheck check) => check switch
    {
        CellularCheck.Disabled => "Check Android, SIM status and Shizuku on this phone. No calls or permission changes.",
        CellularCheck.UnsupportedOS => "SIM calls need Android 16 or later to check all voice outputs.",
        CellularCheck.UnsupportedHardware => "Android does not report cellular calling support. Check on a voice-capable phone.",
        CellularCheck.AirplaneMode => "Airplane mode is on. Check again when cellular service is available.",
        CellularCheck.SimUnavailable => "Android reports no ready SIM. Check the SIM settings on this phone.",
        CellularCheck.DependencyNotVisible => "Companion cannot see Shizuku. Check whether it is installed and enabled.",
        CellularCheck.VerificationRequired => "A SIM is ready and Shizuku is visible. Voice service, Shizuku access and two-way call audio still need verification.",
        _ => "Android could not confirm the phone status. Check the SIM settings and try again.",
    };

    #endregion
}

/// <summary>One outstanding Android query across activity recreation, even when the system service stalls.</summary>
internal sealed class CellularQuery
{
    #region Private Fields

    private int running;

    #endregion

    #region Public Methods

    public async Task<CellularCheck> Run(Func<CellularCheck> read)
    {
        if (Interlocked.Exchange(ref running, 1) != 0)
        {
            return CellularCheck.Degraded;
        }

        try
        {
            return await Task.Run(read).ConfigureAwait(false);
        }
        finally
        {
            Interlocked.Exchange(ref running, 0);
        }
    }

    #endregion
}
