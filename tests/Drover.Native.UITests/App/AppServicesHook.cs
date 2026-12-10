namespace Drover.Native.Shell;

/// <summary>
/// Starts the checks from a fresh install's state, with no server chosen, and lets the app reach the harness's
/// test server, whose certificate no platform trusts.
/// </summary>
public static partial class AppServices
{
    #region Private Fields

    private static bool forgotten;

    #endregion

    #region Private Methods

    static partial void AddChecks(IServiceCollection services)
    {
        if (Checks.CheckSettings.Current is not { } settings)
        {
            return;
        }

        // Once per run: the app starts its services again when a person chooses another server.
        if (!forgotten && !settings.ChecksRestart)
        {
            new ServerAddress().Forget();
            forgotten = true;
        }

        services.AddSingleton(provider => new AppRequests(
            provider.GetRequiredService<ServerAddress>(),
            provider.GetRequiredService<NativeSession>(),
            settings.Transport()));
#if !__ANDROID__ && !__IOS__
        // This computer's connector reaches the same test server, and the system's folder dialog, which no check can
        // answer, is answered with a folder made for the run.
        services.AddSingleton<IThisComputer>(provider => new DesktopConnector(
            provider.GetRequiredService<DroverApi>(),
            provider.GetRequiredService<SessionState>(),
            provider.GetRequiredService<ISecureStorage>(),
            () => Task.FromResult<string?>(Checks.CheckFolder.Path),
            origin => Checks.CheckFolder.Client(settings, origin),
            provider.GetRequiredService<ILogger<DesktopConnector>>(),
            "0.0.0"));
#endif
    }

    #endregion
}
