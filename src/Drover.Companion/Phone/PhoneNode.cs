namespace Drover.Companion.Phone;

/// <summary>
/// One node of a window's accessibility tree, as the companion reads it from Android and holding nothing of Android:
/// <paramref name="Key"/> is the companion's own number for the node it came from, so an element a bot names can be
/// found again. <paramref name="Kind"/> is the node's class name.
/// </summary>
public sealed record PhoneNode(
    int Key,
    string? Kind,
    string? Text,
    string? Description,
    PhoneBounds Bounds,
    PhoneTraits Traits,
    IReadOnlyList<PhoneNode> Children);


/// <summary>What a node is and what can be done with it.</summary>
[Flags]
public enum PhoneTraits
{
    None = 0,
    Clickable = 1,
    LongClickable = 2,
    Editable = 4,
    Password = 8,
    Scrollable = 16,
    Checkable = 32,
    Checked = 64,
    Disabled = 128,
    Focused = 256,
    Selected = 512,
}


/// <summary>A rectangle on the display in pixels: the right and bottom edges are just outside it.</summary>
public readonly record struct PhoneBounds(int Left, int Top, int Right, int Bottom)
{
    #region Properties

    public int Width => Math.Max(0, Right - Left);

    public int Height => Math.Max(0, Bottom - Top);

    public bool IsEmpty => Width == 0 || Height == 0;

    #endregion

    #region Public Methods

    public bool Contains(int x, int y) => x >= Left && x < Right && y >= Top && y < Bottom;

    /// <summary>The part of this rectangle that lies inside <paramref name="other"/>, empty when they do not meet.</summary>
    public PhoneBounds Within(PhoneBounds other) =>
        new(Math.Max(Left, other.Left), Math.Max(Top, other.Top), Math.Min(Right, other.Right), Math.Min(Bottom, other.Bottom));

    #endregion
}
