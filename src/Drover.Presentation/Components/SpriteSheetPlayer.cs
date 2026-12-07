namespace Drover.Ui.Components;

/// <summary>
/// What an animated look shows at one moment: the pose it is leaving, the pose it is reaching and how far between
/// them it is, and where the character is. Offsets are shares of the frame's edge, Y growing downward; the turn is in
/// degrees about the middle of the frame's bottom edge.
/// </summary>
public readonly record struct SpriteSample(int Frame, int NextFrame, float Mix, float X, float Y, float Turn, float Zoom)
{
    #region Properties

    /// <summary>The pose that shows most right now.</summary>
    public int Showing => Mix >= 0.5f ? NextFrame : Frame;

    #endregion
}

/// <summary>
/// Plays one state's motion from a bot's sprite sheet. A state is a list of keys, and the character moves and
/// changes pose smoothly from each key to the next, eased at both ends, as a hand-animated character does; nothing
/// jumps from one picture to another. A change of state is a short move from wherever the character is to the new
/// state's first key. An expression state the sheet leaves out plays the run state it shares a face with. Idle and
/// Failed play once and hold their last key, Rest is still, and reduced motion or a size below 24 px shows one still
/// key for each state. The clock lives in the native avatar; this is the timing the tests and the avatar share.
/// </summary>
public sealed class SpriteSheetPlayer(SpriteSheetBody sheet)
{
    #region Private Fields

    private IReadOnlyList<SpriteFrameBody> keys = [];

    // The key the character is leaving, and the time since it left.
    private int key;

    private double elapsed;

    // Where the character was when the state changed, while it is still on its way to the new state's first key.
    private SpriteFrameBody? arriving;

    private bool once;

    private bool plays;

    private bool shown;

    #endregion

    #region Constants

    /// <summary>How long the character takes to reach a new state's first key from where it was.</summary>
    public const int ArrivalMilliseconds = 220;

    private const int SmallestMovingSize = 24;

    private const int ShortestKeyMilliseconds = 40;

    #endregion

    #region Properties

    /// <summary>True while the character still moves.</summary>
    public bool Moves { get; private set; }

    /// <summary>What shows now, or null when the sheet has no keys for the state.</summary>
    public SpriteSample? Current { get; private set; }

    #endregion

    #region Public Methods

    /// <summary>
    /// Starts a state's motion, moving into it from what showed before, or holds its still key when motion is
    /// reduced or the avatar is small.
    /// </summary>
    public void Show(AvatarState state, bool reducedMotion, int size)
    {
        var named = Has(state) ? state : state.SheetState();
        var before = shown ? Current : null;
        keys = KeysFor(named);
        (key, elapsed, arriving) = (0, 0, null);
        once = named is AvatarState.Idle or AvatarState.Failed;
        plays = named is not AvatarState.Rest && keys.Count > 1;
        shown = keys.Count > 0;
        if (keys.Count == 0)
        {
            (Moves, Current) = (false, null);
            return;
        }

        if (reducedMotion || size < SmallestMovingSize)
        {
            (Moves, Current) = (false, At(once ? keys[^1] : keys[0]));
            return;
        }

        if (before is { } was && !Same(was, At(keys[0])))
        {
            arriving = new SpriteFrameBody(was.Showing, ArrivalMilliseconds, was.X, was.Y, was.Turn, was.Zoom);
            (Moves, Current) = (true, At(arriving));
            return;
        }

        (Moves, Current) = (plays, At(keys[0]));
    }

    /// <summary>Starts the state's motion again from its first key, as a preview's Play again does.</summary>
    public void Replay(AvatarState state, bool reducedMotion, int size)
    {
        shown = false;
        Show(state, reducedMotion, size);
    }

    /// <summary>Moves on by the time that passed. True when what shows changed.</summary>
    public bool Advance(TimeSpan delta)
    {
        if (!Moves || keys.Count == 0)
        {
            return false;
        }

        elapsed += delta.TotalMilliseconds;
        while (Moves)
        {
            var (from, to) = arriving is { } came ? (came, keys[0]) : (keys[key], keys[(key + 1) % keys.Count]);
            var duration = Math.Max(ShortestKeyMilliseconds, from.Milliseconds);
            if (elapsed < duration)
            {
                Current = Between(from, to, (float)(elapsed / duration));
                break;
            }

            elapsed -= duration;
            Current = At(to);
            if (arriving is not null)
            {
                arriving = null;
                Moves = plays;
                continue;
            }

            key++;
            if (once && key >= keys.Count - 1)
            {
                Moves = false;
            }
            else if (key >= keys.Count)
            {
                key = 0;
            }
        }

        return true;
    }

    #endregion

    #region Private Methods

    private static SpriteSample At(SpriteFrameBody key) =>
        new(key.Frame, key.Frame, 0, key.X, key.Y, key.Turn, Zoom(key));

    // Eased at both ends, so the character gathers speed and settles instead of starting and stopping at once.
    private static SpriteSample Between(SpriteFrameBody from, SpriteFrameBody to, float share)
    {
        var eased = (float)(0.5 - (0.5 * Math.Cos(Math.Clamp(share, 0, 1) * Math.PI)));
        return new(
            from.Frame,
            to.Frame,
            from.Frame == to.Frame ? 0 : eased,
            Lerp(from.X, to.X, eased),
            Lerp(from.Y, to.Y, eased),
            Lerp(from.Turn, to.Turn, eased),
            Lerp(Zoom(from), Zoom(to), eased));
    }

    private static float Lerp(float from, float to, float share) => from + ((to - from) * share);

    // A zoom left out of an older sheet reads as 0, and means the pose at its own size.
    private static float Zoom(SpriteFrameBody key) => key.Zoom > 0 ? key.Zoom : 1;

    private static bool Same(SpriteSample one, SpriteSample other) =>
        one.Showing == other.Showing
        && Math.Abs(one.X - other.X) < 0.0005f
        && Math.Abs(one.Y - other.Y) < 0.0005f
        && Math.Abs(one.Turn - other.Turn) < 0.05f
        && Math.Abs(one.Zoom - other.Zoom) < 0.0005f;

    private bool Has(AvatarState state) =>
        sheet.States.TryGetValue(state.ToString(), out var found) && found.Count > 0;

    private IReadOnlyList<SpriteFrameBody> KeysFor(AvatarState state)
    {
        if (sheet.States.TryGetValue(state.ToString(), out var found) && found.Count > 0)
        {
            return found;
        }

        if (sheet.States.TryGetValue(AvatarState.Rest.ToString(), out var rest) && rest.Count > 0)
        {
            return rest;
        }

        return sheet.States.Values.FirstOrDefault(candidate => candidate.Count > 0) ?? [];
    }

    #endregion
}
