namespace Drover.Engine.Bots;

/// <summary>
/// One key of a state's motion: a pose, how the character is set in it, and how long it takes to reach the next key.
/// Offsets are shares of the frame's edge, so a look moves the same at every size. Y grows downward. The player
/// carries the character smoothly from each key to the next, so two keys alike hold it still.
/// </summary>
internal readonly record struct LookMove(
    LookPose Pose,
    int Milliseconds,
    float X = 0,
    float Y = 0,
    float Turn = 0,
    float Zoom = 1);

/// <summary>The written sheet, its description, and the still picture that is the sheet's resting frame.</summary>
internal sealed record LookAnimation(byte[] Sheet, int Width, int Height, SpriteSheet Description, byte[] Still, int Edge);

/// <summary>
/// Builds an animated look from one set of poses. The sheet holds each pose once, as it was drawn. A state is a
/// short piece of motion written as keys: which pose, where the head is, and how long the way to the next key
/// takes. The player moves the character through them smoothly, the way a game moves a character between the key
/// drawings of an animation, so nothing is one picture replaced by another. The motions are written to read as a
/// person's: a tilt that drifts while thinking with a finger tapping the chin, eyes that follow a line while
/// writing, a mouth that opens and closes on an uneven beat while talking.
/// </summary>
internal static class LookAnimator
{
    #region Private Fields

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Constants

    // A head and shoulders is cut flat at the bottom. Setting it a little low keeps that cut out of sight when the
    // character lifts or turns.
    private const float BustDrop = 0.05f;

    // A picture that kept its background fills its square, so it is drawn a little large and moves inside the slack.
    private const float OpaqueZoom = 1.06f;

    private const float TurnAsSlide = 0.006f;

    private const int RestMilliseconds = 1000;

    #endregion

    #region Public Methods

    /// <summary>The keys of a state, in the order they play.</summary>
    public static IReadOnlyList<LookMove> Moves(string state) => state switch
    {
        // Eyes up, a finger on the chin that taps twice, and a tilt that drifts from one side to the other.
        BotLookStates.Thinking =>
        [
            new(LookPose.Think, 700, Turn: 1.5f),
            new(LookPose.Think, 150, Y: -0.004f, Turn: 2.2f),
            new(LookPose.Tap, 130, Y: -0.004f, Turn: 2.2f),
            new(LookPose.Think, 150, Y: -0.004f, Turn: 2.2f),
            new(LookPose.Tap, 130, Y: -0.004f, Turn: 2.2f),
            new(LookPose.Think, 900, Y: -0.004f, Turn: 2.2f),
            new(LookPose.Think, 800, X: 0.004f, Turn: -1.2f),
            new(LookPose.Think, 600, X: 0.004f, Turn: -1.8f),
        ],

        // Eyes down on the work, following a line across and back, with a glance up now and then.
        BotLookStates.Writing =>
        [
            new(LookPose.Focus, 650, X: -0.010f, Turn: -1),
            new(LookPose.Focus, 650, X: 0.010f, Turn: 1),
            new(LookPose.Focus, 650, X: -0.010f, Turn: -1),
            new(LookPose.Focus, 320, X: 0.010f, Turn: 1),
            new(LookPose.Neutral, 480, Y: -0.004f),
            new(LookPose.Neutral, 320, Y: -0.004f),
        ],

        // Leaning in and busy: quick small nods, a little to each side.
        BotLookStates.Tool =>
        [
            new(LookPose.Focus, 260, Y: 0.006f, Zoom: 1.02f),
            new(LookPose.Focus, 260, Y: -0.002f, Turn: 1.2f, Zoom: 1.02f),
            new(LookPose.Focus, 260, Y: 0.006f, Zoom: 1.02f),
            new(LookPose.Focus, 260, Y: -0.002f, Turn: -1.2f, Zoom: 1.02f),
        ],

        // Looking at the person, a blink, then a questioning tilt that is held and let go.
        BotLookStates.Waiting =>
        [
            new(LookPose.Neutral, 1600),
            new(LookPose.Neutral, 70),
            new(LookPose.Blink, 60),
            new(LookPose.Blink, 90),
            new(LookPose.Neutral, 1200),
            new(LookPose.Neutral, 450),
            new(LookPose.Curious, 900, Turn: 2),
            new(LookPose.Curious, 450, Turn: 2.5f),
        ],

        // Settles, the eyes close, and the head sinks. Played once.
        BotLookStates.Idle =>
        [
            new(LookPose.Neutral, 900),
            new(LookPose.Neutral, 500, Y: 0.004f),
            new(LookPose.Blink, 1200, Y: 0.012f, Turn: 1),
            new(LookPose.Blink, 1000, Y: 0.022f, Turn: 2.5f),
        ],

        // The face falls and the head drops to one side. Played once.
        BotLookStates.Failed =>
        [
            new(LookPose.Neutral, 220),
            new(LookPose.Sad, 700, Y: 0.012f),
            new(LookPose.Sad, 900, Y: 0.030f, Turn: -2.5f),
        ],

        // The mouth opens and closes on an uneven beat, as speech does, with the head stressing some of the words.
        BotLookStates.Talking =>
        [
            new(LookPose.Neutral, 90),
            new(LookPose.Talk, 130, Y: -0.006f),
            new(LookPose.Neutral, 80),
            new(LookPose.Talk, 110, Turn: 0.8f),
            new(LookPose.Neutral, 70, Y: 0.002f),
            new(LookPose.Talk, 160, Y: -0.008f, Turn: -0.6f, Zoom: 1.01f),
            new(LookPose.Neutral, 120),
            new(LookPose.Talk, 100),
            new(LookPose.Neutral, 240, Turn: 0.5f),
        ],

        // Two nods, the second smaller, then a rest.
        BotLookStates.Yes =>
        [
            new(LookPose.Neutral, 150),
            new(LookPose.Neutral, 170, Y: 0.035f),
            new(LookPose.Neutral, 150, Y: -0.004f),
            new(LookPose.Neutral, 190, Y: 0.028f),
            new(LookPose.Neutral, 600),
        ],

        // A shake of the head that dies away, then a rest.
        BotLookStates.No =>
        [
            new(LookPose.Neutral, 130),
            new(LookPose.Neutral, 170, X: -0.030f, Turn: -2),
            new(LookPose.Neutral, 170, X: 0.030f, Turn: 2),
            new(LookPose.Neutral, 170, X: -0.022f, Turn: -1.5f),
            new(LookPose.Neutral, 150, X: 0.014f, Turn: 1),
            new(LookPose.Neutral, 600),
        ],

        // A bounce with a small landing, then another, lower.
        BotLookStates.Excited =>
        [
            new(LookPose.Happy, 140),
            new(LookPose.Happy, 160, Y: -0.045f, Zoom: 1.02f),
            new(LookPose.Happy, 120, Y: 0.006f, Zoom: 0.99f),
            new(LookPose.Happy, 160, Y: -0.032f, Zoom: 1.015f),
            new(LookPose.Happy, 500),
        ],

        // Leaning in with the head to one side, and a little further.
        BotLookStates.Curious =>
        [
            new(LookPose.Curious, 1000, Turn: 3, Zoom: 1.02f),
            new(LookPose.Curious, 1000, Y: -0.004f, Turn: 4.5f, Zoom: 1.03f),
        ],

        // Head down, and lower.
        BotLookStates.Sorry =>
        [
            new(LookPose.Sad, 1100, Y: 0.020f, Turn: -1),
            new(LookPose.Sad, 1100, Y: 0.032f, Turn: -2),
        ],
        _ => [new(LookPose.Neutral, RestMilliseconds)],
    };

    public static LookAnimation? Compose(LookPoses poses, int maxFramesPerState, int maxBytes)
    {
        var edge = poses.Edge;
        List<SKBitmap> cells = [];
        Dictionary<string, IReadOnlyList<SpriteFrame>> states = [];
        foreach (var state in BotLookStates.All)
        {
            List<SpriteFrame> keys = [];
            foreach (var move in Moves(state).Take(Math.Max(1, maxFramesPerState)))
            {
                var picture = poses.For(move.Pose);
                var index = cells.FindIndex(cell => ReferenceEquals(cell, picture));
                if (index < 0)
                {
                    index = cells.Count;
                    cells.Add(picture);
                }

                keys.Add(Key(index, move, poses));
            }

            states[state] = keys;
        }

        var columns = (int)Math.Ceiling(Math.Sqrt(cells.Count));
        var rows = (int)Math.Ceiling(cells.Count / (double)columns);
        using var sheet = new SKBitmap(new SKImageInfo(columns * edge, rows * edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        using (var canvas = new SKCanvas(sheet))
        {
            canvas.Clear(SKColors.Transparent);
            for (var index = 0; index < cells.Count; index++)
            {
                using var image = SKImage.FromBitmap(cells[index]);
                canvas.DrawImage(image, SKRect.Create(index % columns * edge, index / columns * edge, edge, edge), sampling);
            }

            canvas.Flush();
        }

        using var still = new SKBitmap(new SKImageInfo(edge, edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        using (var canvas = new SKCanvas(still))
        {
            canvas.Clear(SKColors.Transparent);
            Draw(canvas, poses.For(LookPose.Neutral), states[BotLookStates.Rest][0], edge);
            canvas.Flush();
        }

        var written = Png(sheet);
        var stillBytes = Png(still);
        if (written is null || stillBytes is null || written.Length > maxBytes)
        {
            return null;
        }

        return new LookAnimation(
            written,
            sheet.Width,
            sheet.Height,
            new SpriteSheet
            {
                FrameWidth = edge,
                FrameHeight = edge,
                States = states,
            },
            stillBytes,
            edge);
    }

    #endregion

    #region Private Methods

    // Where a move puts the character, as the sheet says it: from the middle of the frame's bottom edge. A cut-out
    // stands a little low. A picture that kept its background cannot turn or leave its square, so it is drawn
    // large and a turn becomes a slide inside the slack.
    private static SpriteFrame Key(int cell, LookMove move, LookPoses poses)
    {
        if (poses.CutOut)
        {
            return new SpriteFrame(cell, move.Milliseconds, move.X, (poses.Bust ? BustDrop : 0) + move.Y, move.Turn, move.Zoom);
        }

        var zoom = OpaqueZoom + move.Zoom - 1;
        var slack = (zoom - 1) / 2;
        return new SpriteFrame(
            cell,
            move.Milliseconds,
            Math.Clamp(move.X + (move.Turn * TurnAsSlide), -slack, slack),
            Math.Clamp(slack + move.Y, 0, zoom - 1),
            0,
            zoom);
    }

    // One pose set as a key says, the way the player draws it.
    private static void Draw(SKCanvas canvas, SKBitmap picture, SpriteFrame key, int edge)
    {
        using var image = SKImage.FromBitmap(picture);
        canvas.Translate((0.5f + key.X) * edge, (1 + key.Y) * edge);
        canvas.RotateDegrees(key.Turn);
        canvas.Scale(key.Zoom);
        canvas.DrawImage(image, new SKRect(-edge / 2f, -edge, edge / 2f, 0), sampling);
    }

    private static byte[]? Png(SKBitmap bitmap)
    {
        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded?.ToArray();
    }

    #endregion
}
