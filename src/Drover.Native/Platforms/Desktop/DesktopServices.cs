namespace Drover.Native.Platform;

/// <summary>
/// What the app is given on a desktop beyond any device: saving and opening a conversation's files, keeping the
/// sign-in in the operating system's credential store, and a listener on this computer's loopback address that a
/// browser comes back to after a tool server's sign-in page. The listener starts the first time a sign-in asks for it.
/// A model provider's sign-in has its own listener, which listens only while one is waiting. The connector that lets the
/// person's bots work in a folder here runs inside the app (<see cref="DesktopConnector"/>), and with it this
/// computer's screen (<see cref="DesktopScreen"/>), through the pinned driver (<see cref="DriverScreenSource"/>).
/// </summary>
internal static class DesktopServices
{
    #region Public Methods

    public static IServiceCollection AddDevice(this IServiceCollection services)
    {
        services.AddHttpClient("desktop-updates");
        services.AddHttpClient(DriverStore.HttpClient);
        return services
            .AddSingleton<IFileDelivery, DesktopFileDelivery>()
            .AddSingleton<DesktopAudio>()
            .AddSingleton<IAudioCapture>(provider => provider.GetRequiredService<DesktopAudio>())
            .AddSingleton<IAudioPlayback>(provider => provider.GetRequiredService<DesktopAudio>())
            .AddSingleton<DesktopNotificationSelections>()
            .AddSingleton<DesktopNotificationSink>()
            .AddSingleton<ILiveNotifications, DesktopNotifications>()
            .AddSingleton<ILiveNotificationStatus>(provider =>
                (DesktopNotifications)provider.GetRequiredService<ILiveNotifications>())
            .AddSingleton<ISecureStorage>(provider => new DesktopSecrets(
                SystemSecrets.Open,
                provider.GetRequiredService<ILogger<DesktopSecrets>>()))
            .AddSingleton(provider => DesktopSignInReturn.Open(
                ticket => PlatformShell.Incoming.Open(Addresses.ToolSignInReturn(ticket)),
                provider.GetRequiredService<ILogger<DesktopSignInReturn>>()))
            .AddSingleton(provider => new AppSignInReturn(provider.GetRequiredService<DesktopSignInReturn>().Address))
            .AddSingleton<IModelSignInListener, DesktopModelSignInListener>()
            .AddSingleton<IDesktopUpdates, DesktopUpdates>()
            .AddSingleton<IScreenSource>(ScreenSource)
            .AddSingleton(provider => new DesktopScreen(
                provider.GetRequiredService<IScreenSource>(),
                provider.GetRequiredService<ISecureStorage>(),
                DesktopScreen.AppsFile,
                provider.GetRequiredService<ILogger<DesktopScreen>>(),
                () => OpenTestWindow(provider.GetRequiredService<ILogger<DesktopScreen>>()),
                () => Restart(provider.GetRequiredService<ILogger<DesktopScreen>>())))
            .AddSingleton<IThisComputer>(provider => ReturnToChecks(provider.GetRequiredService<ILogger<DesktopScreen>>(), new DesktopConnector(
                provider.GetRequiredService<DroverApi>(),
                provider.GetRequiredService<SessionState>(),
                provider.GetRequiredService<ISecureStorage>(),
                PickFolder,
                ConnectorHttp.Create,
                provider.GetRequiredService<ILogger<DesktopConnector>>(),
                typeof(App).Assembly.GetName().Version?.ToString(3),
                provider.GetRequiredService<DesktopScreen>())));
    }

    #endregion

    #region Private Methods

    // After the app was started again from the check panel, it opens on the screen the person left.
    private static DesktopConnector ReturnToChecks(ILogger logger, DesktopConnector connector)
    {
        if (AppRestart.TakeMarker(AppRestart.MarkerFile, logger))
        {
            PlatformShell.Incoming.Open(Addresses.Computers);
        }

        return connector;
    }

    private static Task<IScreenTestWindow> OpenTestWindow(ILogger logger) =>
        ((App)Application.Current).MainWindow is { } main
            ? ScreenTestWindow.Open(main, logger)
            : Task.FromException<IScreenTestWindow>(new ConnectorRefusedException("The app has no window yet."));

    private static Task Restart(ILogger logger)
    {
        var main = ((App)Application.Current).MainWindow;
        AppRestart.Restart(
            AppRestart.MarkerFile,
            LocalProcess.StartDetached,
            () => main?.DispatcherQueue.TryEnqueue(main.Close),
            logger);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The screen through the pinned driver. The driver is fetched by a client of its own, which sends no cookie and
    /// no credential of this app, to the one address the pin names.
    /// </summary>
    private static DriverScreenSource ScreenSource(IServiceProvider provider)
    {
        var logger = provider.GetRequiredService<ILogger<DriverScreenSource>>();
        var pin = DriverPin.Read();
        var clients = provider.GetRequiredService<IHttpClientFactory>();
        return new DriverScreenSource(
            pin,
            new DriverStore(pin, DriverPin.ThisSystem, DriverStore.DefaultFolder, () => clients.CreateClient(DriverStore.HttpClient), logger),
            new ScreenSystem(
                pid => LocalProcess.ProgramOf(pid, logger),
                OperatingSystem.IsLinux() ? cancellationToken => LinuxSessionBus.Locked(logger, cancellationToken) : _ => Task.FromResult(ScreenPlatform.IsLocked()),
                ScreenPlatform.IsElevated,
                ScreenPictures.AsPng,
                new DesktopOpening(LocalProcess.Platform, OpeningReads.ThisComputer(logger), logger),
                ScreenPictures.AsJpeg),
            StopKey(logger),
            typeof(App).Assembly.GetName().Version?.ToString(3) ?? "0.0.0",
            logger,
            open: async page => await Launcher.LaunchUriAsync(page),
            probes: OperatingSystem.IsLinux() ? LinuxSessionBus.Probes(logger) : null);
    }

    // Esc where the system lets an app have it: Windows, and an X11 session. A Wayland session has no such key.
    private static IStopKey? StopKey(ILogger logger)
    {
        if (OperatingSystem.IsWindows())
        {
            return new WindowsStopKey(logger);
        }

        return OperatingSystem.IsLinux() && LinuxDesktop.Detect(Environment.GetEnvironmentVariable).Session == LinuxDesktop.X11
            ? new X11StopKey(logger)
            : null;
    }

    private static async Task<string?> PickFolder()
    {
        var picker = new Windows.Storage.Pickers.FolderPicker
        {
            SuggestedStartLocation = Windows.Storage.Pickers.PickerLocationId.DocumentsLibrary,
        };
        picker.FileTypeFilter.Add("*");
        return (await picker.PickSingleFolderAsync())?.Path;
    }

    #endregion
}
