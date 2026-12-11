namespace Drover.Companion;

/// <summary>
/// What Android's package manager says of an app: the name the phone shows for it, and the companion's own version.
/// Android shows the companion only the apps that can be started, so any other is named by its package.
/// </summary>
public static class Packages
{
    #region Private Fields

    /// <summary>
    /// Each app's name once read, since every list of windows and every action names the apps on the screen and the
    /// package manager is slow to ask. Kept for the process: an app renamed by an update shows its new name next time.
    /// </summary>
    private static readonly ConcurrentDictionary<string, string> labels = new(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>An app's name as the phone shows it, or its package name when Android does not say.</summary>
    public static string Label(Context context, string package, ILogger logger) =>
        labels.TryGetValue(package, out var known) ? known : labels.GetOrAdd(package, Read(context, package, logger));

    /// <summary>The companion's own version, as the server is told it.</summary>
    public static string Version(Context context, ILogger logger)
    {
        try
        {
            var info = OperatingSystem.IsAndroidVersionAtLeast(33)
                ? context.PackageManager?.GetPackageInfo(context.PackageName!, PackageManager.PackageInfoFlags.Of(0L))
                : context.PackageManager?.GetPackageInfo(context.PackageName!, 0);
            return info?.VersionName ?? "0";
        }
        catch (PackageManager.NameNotFoundException missing)
        {
            logger.LogWarning(missing, "The companion's own version could not be read.");
            return "0";
        }
    }

    #endregion

    #region Private Methods

    private static string Read(Context context, string package, ILogger logger)
    {
        try
        {
            var info = OperatingSystem.IsAndroidVersionAtLeast(33)
                ? context.PackageManager?.GetApplicationInfo(package, PackageManager.ApplicationInfoFlags.Of(0L))
                : context.PackageManager?.GetApplicationInfo(package, 0);
            return info is null ? package : context.PackageManager?.GetApplicationLabel(info) ?? package;
        }
        catch (PackageManager.NameNotFoundException hidden)
        {
            logger.LogDebug(hidden, "Android does not show the companion that app, so it is named by its package.");
            return package;
        }
    }

    #endregion
}
