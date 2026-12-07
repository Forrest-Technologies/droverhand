namespace Drover.Domain.Bots;

/// <summary>
/// One key of a state's motion: the pose shown, by its place in the sheet's grid, where the character is, and how
/// long it takes to reach the next key. The character moves and changes pose smoothly from each key to the next, so
/// two keys with the same pose and place hold still. <see cref="X"/> and <see cref="Y"/> are shares of the frame's
/// edge, with Y growing downward; <see cref="Turn"/> is in degrees about the middle of the frame's bottom edge;
/// <see cref="Zoom"/> of 1 is the pose at its own size. A key that names none of them is the pose as drawn.
/// </summary>
public sealed record SpriteFrame(int Frame, int Milliseconds, float X = 0, float Y = 0, float Turn = 0, float Zoom = 1);

/// <summary>
/// A bot's animated look: the frame size, and the keys of each state's motion. The frame's place is its index
/// in the sheet's grid, counted from the top left. A description made elsewhere is data the server checks, never
/// code.
/// </summary>
public sealed record SpriteSheet
{
    #region Properties

    public required int FrameWidth { get; init; }

    public required int FrameHeight { get; init; }

    public required IReadOnlyDictionary<string, IReadOnlyList<SpriteFrame>> States { get; init; }

    #endregion

    #region Public Methods

    /// <summary>The frames of a state, or of the run state an absent expression falls back to.</summary>
    public IReadOnlyList<SpriteFrame> FramesFor(string state)
    {
        var named = BotLookStates.Read(state) ?? state;
        if (States.TryGetValue(named, out var frames) && frames.Count > 0)
        {
            return frames;
        }

        return States[BotLookStates.FallbackFor(named)];
    }

    #endregion
}

/// <summary>The checked sheet, in the state names the server uses, or the sentence saying which rule it broke.</summary>
public sealed record SpriteSheetCheck(SpriteSheet? Sheet, string? Refusal)
{
    #region Public Methods

    public static SpriteSheetCheck Keep(SpriteSheet sheet) => new(sheet, null);

    public static SpriteSheetCheck Refuse(string sentence) => new(null, sentence);

    #endregion
}

/// <summary>
/// Checks a sheet's description against its image and the deployment's rules. Every run state must be present,
/// every frame must lie inside the image, a key must last at least 40 ms so nothing flashes, and a key may move the
/// character only a little, so it stays in its frame.
/// </summary>
public static class SpriteSheetRules
{
    #region Constants

    public const int MinimumFrameMilliseconds = 40;

    public const float MaxSlide = 0.25f;

    public const float MaxTurn = 20;

    public const float MinZoom = 0.8f;

    public const float MaxZoom = 1.25f;

    #endregion

    #region Public Methods

    public static SpriteSheetCheck Validate(
        SpriteSheet sheet,
        int sheetWidth,
        int sheetHeight,
        int maxFramesPerState,
        int maxFrameEdge)
    {
        if (sheetWidth <= 0 || sheetHeight <= 0)
        {
            return SpriteSheetCheck.Refuse("The animation sheet has no picture.");
        }

        if (sheet.FrameWidth <= 0 || sheet.FrameHeight <= 0)
        {
            return SpriteSheetCheck.Refuse("The sheet needs a frame width and height of at least 1 pixel.");
        }

        if (sheet.FrameWidth > maxFrameEdge || sheet.FrameHeight > maxFrameEdge)
        {
            return SpriteSheetCheck.Refuse(
                $"The sheet's frames are {sheet.FrameWidth} by {sheet.FrameHeight} pixels. This server allows at most {maxFrameEdge} (MaxLookFrameEdgePixels).");
        }

        var columns = sheetWidth / sheet.FrameWidth;
        var rows = sheetHeight / sheet.FrameHeight;
        if (columns <= 0 || rows <= 0)
        {
            return SpriteSheetCheck.Refuse("The sheet is smaller than one frame.");
        }

        var frameCount = columns * rows;
        Dictionary<string, IReadOnlyList<SpriteFrame>> states = [];

        foreach (var (named, frames) in sheet.States)
        {
            if (BotLookStates.Read(named) is not { } state)
            {
                return SpriteSheetCheck.Refuse($"The sheet names a state DroverHand does not use: {named}.");
            }

            if (states.ContainsKey(state))
            {
                return SpriteSheetCheck.Refuse($"The sheet names {state} more than once.");
            }

            if (frames is not { Count: > 0 } list)
            {
                return SpriteSheetCheck.Refuse($"The sheet has no frames for {state}.");
            }

            if (list.Count > maxFramesPerState)
            {
                return SpriteSheetCheck.Refuse(
                    $"The sheet has {list.Count} frames for {state}. This server allows at most {maxFramesPerState} (MaxLookFramesPerState).");
            }

            foreach (var frame in list)
            {
                if (frame is null || frame.Frame < 0 || frame.Frame >= frameCount)
                {
                    return SpriteSheetCheck.Refuse(
                        $"Frame {frame?.Frame ?? 0} of {state} is outside the image.");
                }

                if (frame.Milliseconds < MinimumFrameMilliseconds)
                {
                    return SpriteSheetCheck.Refuse(
                        $"Frame {frame.Frame} of {state} lasts {frame.Milliseconds} ms. Every frame must last at least {MinimumFrameMilliseconds} ms.");
                }

                if (!InPlace(frame))
                {
                    return SpriteSheetCheck.Refuse(
                        $"Frame {frame.Frame} of {state} moves the character out of its frame.");
                }
            }

            // A zoom left out, or written as 0, is the pose at its own size.
            states[state] = [.. list.Select(frame => frame.Zoom == 0 ? frame with { Zoom = 1 } : frame)];
        }

        foreach (var state in BotLookStates.Run)
        {
            if (!states.ContainsKey(state))
            {
                return SpriteSheetCheck.Refuse($"The sheet has no frames for {state}.");
            }
        }

        return SpriteSheetCheck.Keep(
            sheet with
            {
                States = states,
            });
    }

    #endregion

    #region Private Methods

    // A number that is not one (NaN) fails every comparison, so it is refused here too.
    private static bool InPlace(SpriteFrame frame) =>
        Math.Abs(frame.X) <= MaxSlide
        && Math.Abs(frame.Y) <= MaxSlide
        && Math.Abs(frame.Turn) <= MaxTurn
        && (frame.Zoom == 0 || frame.Zoom is >= MinZoom and <= MaxZoom);

    #endregion
}
