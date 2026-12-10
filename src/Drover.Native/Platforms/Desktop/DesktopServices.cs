namespace Drover.Native.Platform;

/// <summary>
/// What the app is given on a desktop beyond any device: saving and opening a conversation's files, keeping the
/// sign-in in the operating system's credential store, and a listener on this computer's loopback address that a
/// browser comes back to after a tool server's sign-in page. The listener starts the first time a sign-in asks for it.
/// A model provider's sign-in has its own listener, which listens only while one is waiting. The connector that lets the
/// person's bots work in a folder here runs inside the app (<see cref="DesktopConnector"/>), and with it this
/// computer's screen (<see cref="DesktopScreen"/>), which this build has no driver for yet (<see cref="NoScreenSource"/>).
/// </summary>
internal static class DesktopServices
{
    public static IServiceCollection AddDevice(this IServiceCollection services)
    {
        services.AddHttpClient("desktop-updates");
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
            .AddSingleton<IScreenSource, NoScreenSource>()
            .AddSingleton(provider => new DesktopScreen(
                provider.GetRequiredService<IScreenSource>(),
                provider.GetRequiredService<ISecureStorage>(),
                DesktopScreen.AppsFile,
                provider.GetRequiredService<ILogger<DesktopScreen>>()))
            .AddSingleton<IThisComputer>(provider => new DesktopConnector(
                provider.GetRequiredService<DroverApi>(),
                provider.GetRequiredService<SessionState>(),
                provider.GetRequiredService<ISecureStorage>(),
                PickFolder,
                ConnectorHttp.Create,
                provider.GetRequiredService<ILogger<DesktopConnector>>(),
                typeof(App).Assembly.GetName().Version?.ToString(3),
                provider.GetRequiredService<DesktopScreen>()));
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
}
