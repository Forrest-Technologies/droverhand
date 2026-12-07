namespace Drover.Presentation.Tests.Support;

/// <summary>A bot editor made by hand, for a test that answers through an API of its own instead of the app's services.</summary>
public static class BotEditors
{
    #region Public Methods

    public static BotEditorViewModel Make(DroverApi api, SessionState session, Navigator navigator, ToastService toasts)
    {
        var playback = new FakePlayback();
        var reader = new ReadAloudViewModel(
            new SpaceVoice(api, session, NullLogger<SpaceVoice>.Instance),
            api,
            session,
            playback,
            toasts,
            NullLogger<ReadAloudViewModel>.Instance);
        return new(api, session, navigator, toasts, reader, playback, NullLogger<BotEditorViewModel>.Instance);
    }

    #endregion
}
