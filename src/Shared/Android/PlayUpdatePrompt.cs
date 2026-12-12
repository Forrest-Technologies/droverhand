namespace Drover.App.Platforms.Android;

/// <summary>Only the current foreground visit can start Play's update screen.</summary>
internal sealed class PlayUpdatePrompt
{
    #region Private Fields

    private int visit;

    #endregion

    #region Public Methods

    public int Resume() => ++visit;

    public void Pause() => visit++;

    public bool ShouldStart(int request, bool interrupted, int version, int lastVersion, long lastPrompt, long now) =>
        request == visit && (interrupted || version != lastVersion || now < lastPrompt || now - lastPrompt >= 86400);

    #endregion
}
