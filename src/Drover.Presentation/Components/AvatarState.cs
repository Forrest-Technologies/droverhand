namespace Drover.Ui.Components;

/// <summary>
/// What the bot behind an avatar is doing right now. The visor shows it, and an animated look plays the matching
/// loop. A sheet may leave an expression state out and falls back to the run state it shares a face with.
/// </summary>
public enum AvatarState
{
    Rest,
    Thinking,
    Writing,
    Tool,
    Waiting,
    Idle,
    Failed,
    Talking,
    Yes,
    No,
    Excited,
    Curious,
    Sorry,
    Listening,
}

/// <summary>The run state a sheet uses when it has no frames for an expression.</summary>
public static class AvatarStates
{
    #region Public Methods

    public static AvatarState SheetState(this AvatarState state) =>
        state is AvatarState.Listening ? AvatarState.Rest : Enum.Parse<AvatarState>(BotLookStates.Fallback(state.ToString()));

    #endregion
}
