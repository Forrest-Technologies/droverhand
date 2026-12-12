#if DROVER_PLAY
namespace Drover.Native.Droid;

/// <summary>Google Play owns the consent screen, download, installation and restart.</summary>
internal sealed class PlayUpdates
{
    #region Private Fields

    private readonly PlayUpdatePrompt prompt = new();

    #endregion

    #region Constants

    private const int UpdateRequest = 16902;

    #endregion

    #region Public Methods

    public void Pause() => prompt.Pause();

    public async Task Resume(MainActivity activity)
    {
        var visit = prompt.Resume();
        try
        {
            var manager = AppUpdateManagerFactory.Create(activity.ApplicationContext!);
            var info = await manager.GetAppUpdateInfo().AsAsync<AppUpdateInfo>().WaitAsync(TimeSpan.FromSeconds(15));
            if (activity.IsDestroyed || activity.IsFinishing)
            {
                return;
            }

            var availability = info.UpdateAvailability();
            var interrupted = availability == UpdateAvailability.DeveloperTriggeredUpdateInProgress;
            var options = AppUpdateOptions.DefaultOptions(AppUpdateType.Immediate);
            if (!interrupted && (availability != UpdateAvailability.UpdateAvailable || !info.IsUpdateTypeAllowed(options)))
            {
                return;
            }

            var settings = activity.GetSharedPreferences("play-updates", FileCreationMode.Private)!;
            var version = info.AvailableVersionCode();
            var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            if (prompt.ShouldStart(visit, interrupted, version, settings.GetInt("version", 0), settings.GetLong("time", 0), now)
                && manager.StartUpdateFlowForResult(info, activity, options, UpdateRequest))
            {
                settings.Edit()!.PutInt("version", version)!.PutLong("time", now)!.Apply();
            }
        }
        catch (Exception failure)
        {
            // Play may be offline or the account may no longer be enrolled. The app remains usable.
            IPlatformApplication.Current?.Services.GetService<ILogger<PlayUpdates>>()?
                .LogInformation("Google Play could not check for or start an update ({Reason})", failure.GetType().Name);
        }
    }

    #endregion
}
#endif
