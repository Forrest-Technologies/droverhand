namespace Drover.Companion;

internal static class CellularProbe
{
    #region Public Methods

    public static CellularCheck Read(Context context, ILogger logger)
    {
        if (!OperatingSystem.IsAndroidVersionAtLeast(36))
        {
            return CellularCheck.UnsupportedOS;
        }

        try
        {
            if (context.PackageManager is not { } packages
                || context.GetSystemService(Context.TelephonyService!) is not Android.Telephony.TelephonyManager phone)
            {
                return CellularCheck.Degraded;
            }

            var calling = packages.HasSystemFeature(PackageManager.FeatureTelephonyCalling!);
            var airplane = Android.Provider.Settings.Global.GetInt(context.ContentResolver,
                Android.Provider.Settings.Global.AirplaneModeOn, -1);
            if (airplane < 0)
            {
                return CellularCheck.Degraded;
            }

            bool? ready = null;
            if (calling && airplane == 0 && phone.ActiveModemCount is > 0 and <= 8 and var slots)
            {
                var states = Enumerable.Range(0, slots).Select(phone.GetSimState).ToArray();
                if (states.Contains(Android.Telephony.SimState.Ready))
                {
                    ready = true;
                }
                else if (!states.Contains(Android.Telephony.SimState.Unknown))
                {
                    ready = false;
                }
            }

            var visible = ready is true && packages.GetLaunchIntentForPackage("moe.shizuku.privileged.api") is not null;
            return CellularGuide.Check(true, calling, airplane != 0, ready, visible);
        }
        catch (Exception error) when (error is Java.Lang.RuntimeException or UnauthorizedAccessException or InvalidOperationException or NotSupportedException or ArgumentException)
        {
            logger.LogWarning(error, "Android declined the local cellular check.");
            return CellularCheck.Degraded;
        }
    }

    #endregion
}
