namespace Drover.Native.Controls;

/// <summary>
/// A pressable control on a plain surface, the base of the icon button, the menu's items, the tabs, and the links
/// of the bar. Its colors are token names, set by the control that uses it. Its focus ring is the plain ink ring, two
/// wide: outside the control with a gap of two, or inside it where something would clip a ring outside.
/// </summary>
public class PlainButton : Pressable
{
    #region Constructors

    public PlainButton()
        : base("DvPlainTemplate")
    {
    }

    #endregion

    #region Properties

    /// <summary>The surface at rest, as a token name. Nothing when null.</summary>
    public string? Fill { get; set; }

    public string? HoverFill { get; set; } = "DvBg3";

    /// <summary>The one pixel line around the surface, as a token name. None when null.</summary>
    public string? Line { get; set; }

    public string Ink { get; set; } = "DvText";

    public string HoverInk { get; set; } = "DvText";

    public string DisabledInk { get; set; } = "DvText3";

    /// <summary>The corner radius, as a token name. Square corners when null.</summary>
    public string? Radius { get; set; } = "DvRadiusControl";

    /// <summary>A line two wide under the control, as a token name: the mark of the showing tab. None when null.</summary>
    public string? Underline { get; set; }

    /// <summary>Draws the focus ring inside the control, for a control inside a scrolling or clipped box.</summary>
    public bool RingInside { get; set; }

    /// <summary>The color the text and any icon inside take in the current state.</summary>
    public Brush CurrentInk => Tokens.Brush(this, !IsEnabled ? DisabledInk : IsHovered ? HoverInk : Ink);

    #endregion

    #region Private Methods

    protected override void Paint()
    {
        var frame = (Border)Frame!;
        var fill = IsEnabled && (IsHeld || IsHovered || (RingInside && HasKeyboardFocus)) ? HoverFill ?? Fill : Fill;
        var focus = Tokens.Number("DvFocusWidth");
        var offset = RingInside ? 0 : Tokens.Number("DvFocusOffset") + focus;

        frame.Background = fill is null ? Tokens.Transparent : Tokens.Brush(this, fill);
        frame.BorderBrush = Line is null ? null : Tokens.Brush(this, Line);
        frame.BorderThickness = new(Line is null ? 0 : Tokens.Number("DvBorder"));
        frame.CornerRadius = new(Radius is null ? 0 : Tokens.Number(Radius));

        if (Line is null)
        {
            // The space of the underline is always kept, so the words do not move when the line appears.
            frame.BorderBrush = Underline is null ? null : Tokens.Brush(this, Underline);
            frame.BorderThickness = new(0, 0, 0, Underline is null ? 0 : focus);
        }

        var ink = CurrentInk;
        Foreground = ink;
        InkParts(Content, ink);

        // The platform draws the ring only when the keyboard moved the focus, which is the rule.
        UseSystemFocusVisuals = true;
        FocusVisualPrimaryBrush = Tokens.Brush(this, Tokens.Focus);
        FocusVisualPrimaryThickness = new(focus);
        FocusVisualSecondaryThickness = new(0);
        FocusVisualMargin = new(-offset);

        // The ring follows the control's corners, as an outline does on the web.
        CornerRadius = new(Radius is null ? 0 : Tokens.Number(Radius) + offset);
        Painted();
    }

    // Words and icons put in the control as elements take its color. A line of text that brings its own style
    // keeps it.
    private static void InkParts(object? content, Brush ink)
    {
        switch (content)
        {
            case TextBlock { Style: null } words:
                words.Foreground = ink;
                break;
            case Icon icon:
                icon.Foreground = ink;
                break;
            case Panel panel:
                foreach (var child in panel.Children)
                {
                    InkParts(child, ink);
                }

                break;
        }
    }

    /// <summary>For a control with parts of its own to recolor, such as an icon.</summary>
    protected virtual void Painted()
    {
    }

    #endregion
}
