namespace Drover.Adapters.LiveAvatars;

/// <summary>The largest encoded picture and frame rate sent to a call client.</summary>
public sealed record AvatarVideoLimits
{
    #region Constructors

    private AvatarVideoLimits(int maxEdge, int framesPerSecond) =>
        (MaxEdge, FramesPerSecond) = (maxEdge, framesPerSecond);

    #endregion

    #region Properties

    public static AvatarVideoLimits Default { get; } = new(720, 25);

    public static AvatarVideoLimits Narrow { get; } = new(360, 15);

    public int MaxEdge { get; }

    public int FramesPerSecond { get; }

    #endregion
}
