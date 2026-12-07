namespace Drover.Presentation.ViewModels;

/// <summary>Connection settings for one live avatar provider in the current space.</summary>
public sealed class AvatarConnectionViewModel(
    SessionState session,
    ILogger logger,
    Func<Guid, Task<LiveAvatarSettings>> load,
    Func<Guid, string, Task<LiveAvatarSettings>> save,
    Func<Guid, Task<LiveAvatarSettings>> disconnect) : ObservableObject
{
    #region Private Fields

    private Guid? settingsSpace;

    private LiveAvatarSettings? settings;

    #endregion

    #region Properties

    public LiveAvatarSettings? Settings => settingsSpace == session.Space?.Id ? settings : null;

    public bool Busy { get; private set; }

    public string? Problem { get; private set; }

    #endregion

    #region Public Methods

    public Task Load() => Change(load);

    public Task<bool> Save(string key) => Change(space => save(space, key));

    public Task Disconnect() => Change(disconnect);

    #endregion

    #region Private Methods

    private async Task<bool> Change(Func<Guid, Task<LiveAvatarSettings>> change)
    {
        if (Busy || session.Space is not { Role: "owner" or "admin", Id: var space })
        {
            return false;
        }

        (Busy, Problem) = (true, null);
        OnPropertyChanged(string.Empty);
        try
        {
            var updated = await change(space);
            if (session.Space?.Id != space)
            {
                return false;
            }

            (settingsSpace, settings) = (space, updated);
            return true;
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("Live avatar settings request failed ({Reason})", failure.GetType().Name);
            Problem = Failures.Sentence(failure, "Try again.");
            return false;
        }
        finally
        {
            Busy = false;
            OnPropertyChanged(string.Empty);
        }
    }

    #endregion
}
