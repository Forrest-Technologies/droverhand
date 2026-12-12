namespace Drover.Ui.Theme;

/// <summary>A device preference. Only the two explicit motion choices may animate.</summary>
public enum WorkspaceBackground
{
    Theme,
    Plain,
    Dots,
    Grid,
    Lines,
    SoftDots,
    SoftGrid,
}

public static class WorkspaceBackgroundExtensions
{
    #region Public Methods

    public static YardTexture Texture(this WorkspaceBackground background, YardTexture theme) => background switch
    {
        WorkspaceBackground.Plain => YardTexture.None,
        WorkspaceBackground.Dots or WorkspaceBackground.SoftDots => YardTexture.Dots,
        WorkspaceBackground.Grid or WorkspaceBackground.SoftGrid => YardTexture.Grid,
        WorkspaceBackground.Lines => YardTexture.Lines,
        _ => theme,
    };

    public static bool Animates(this WorkspaceBackground background, bool reducedMotion) =>
        !reducedMotion && background is WorkspaceBackground.SoftDots or WorkspaceBackground.SoftGrid;

    #endregion
}
