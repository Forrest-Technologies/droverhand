namespace Drover.Native.Platform;

/// <summary>
/// What the app is given on a device. It talks to the one server its person chose, over HTTPS only, following no
/// redirects, with cookies kept in memory. Only the server's address is kept in plain settings. What differs by kind
/// of device (where the sign-in that outlives the app is kept, notifications and shares on a phone, saving files on a
/// desktop) is added by <c>AddDevice</c>, which each platform folder defines. A device that says when the app leaves
/// the screen adds a <see cref="StreamPresence"/>, and the live streams close while it is away.
/// </summary>
internal static class PlatformServices
{
    #region Public Methods

    /// <summary>Log lines go to the process's standard output, where the platform's own log collects them.</summary>
    public static ILoggingBuilder AddPlatformLog(this ILoggingBuilder logging) => logging.AddConsole();

    public static IServiceCollection AddPlatform(this IServiceCollection services) =>
        services
            .AddSingleton<IDeviceSettings, DeviceSettings>()
            .AddSingleton(new UiEnvironment(IsDevelopment: BuildKind.IsDevelopment))
            .AddSingleton<ServerAddress>()
            .AddSingleton<NativeSession>()
            .AddSingleton<AppRequests>()
            .AddSingleton<IServerChoice, DeviceServerChoice>()
            .AddSingleton(PlatformShell.Incoming)
            .AddSingleton(provider => new CallConnection(
                provider.GetRequiredService<AppRequests>().OpenSocket,
                () => !Motion.IsReduced,
                UsesNarrowAvatarVideo))
            .AddDevice()
            .AddModelSignInListener()
            .AddSingleton(provider => new DroverApi(
                new HttpClient(provider.GetRequiredService<AppRequests>(), disposeHandler: false)
                {
                    BaseAddress = AppRequests.Placeholder,
                    // DroverApi applies the limit per request.
                    Timeout = Timeout.InfiniteTimeSpan,
                },
                provider.GetService<StreamPresence>(),
                signedInOrigin: () => provider.GetRequiredService<ServerAddress>().Current));

    #endregion

    #region Private Methods

    private static bool UsesNarrowAvatarVideo()
    {
#if ANDROID || __IOS__
        return true;
#else
        return false;
#endif
    }

    /// <summary>A device whose <c>AddDevice</c> added no listener for a model sign-in's return cannot finish one by itself.</summary>
    private static IServiceCollection AddModelSignInListener(this IServiceCollection services)
    {
        if (!services.Any(service => service.ServiceType == typeof(IModelSignInListener)))
        {
            services.AddSingleton<IModelSignInListener, NoModelSignInListener>();
        }

        return services;
    }

    #endregion
}
