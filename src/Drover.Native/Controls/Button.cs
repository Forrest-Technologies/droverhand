namespace Drover.Native.Controls;

/// <summary>
/// A button on a faceted frame. Quiet by default; primary is the one thing a person came to do, in the color of
/// their intent; danger is for what cannot be taken back. A button names its action: "Connect calendar".
/// </summary>
public sealed class Button : Pressable
{
    #region Constructors

    public Button()
        : base("DvFacetTemplate")
    {
        MinWidth = Targets.Minimum;
        FontSize = Tokens.Number("DvText13");
        Padding = Tokens.Space("DvSpace3", "DvSpace1");
        RegisterPropertyChangedCallback(ContentProperty, (_, _) =>
            ContentTemplate = Content is string ? (DataTemplate)Styles.Dictionary["DvButtonWords"] : null);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty KindProperty =
        Dp.Register<Button, ButtonKind>(nameof(Kind), ButtonKind.Quiet, button => button.Repaint());

    public ButtonKind Kind
    {
        get => (ButtonKind)GetValue(KindProperty);
        set => SetValue(KindProperty, value);
    }

    #endregion

    #region Private Methods

    protected override void Paint()
    {
        var (fill, edge, ink) = Colors();
        var frame = (Facet)Frame!;

        // The hit surface includes the clear space above and below a touch button.
        var inset = Targets.IsCoarse ? Tokens.Number("DvSpace1") : 0;
        frame.Margin = new(0, inset, 0, inset);
        frame.Role = FacetRole.Control;
        frame.Fill = Tokens.Brush(this, fill);
        frame.Edge = Tokens.Brush(this, edge);
        frame.Ring = HasKeyboardFocus ? Tokens.Brush(this, Kind is ButtonKind.Primary ? "DvOnAccent" : Tokens.Focus) : null;
        Foreground = Tokens.Brush(this, ink);
        FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[Kind is ButtonKind.Primary && IsEnabled ? "DvWeightHeading" : "DvWeightLabel"];
    }

    // Fill, edge, and text for the kind and the state. Nothing is lit at rest: the primary action takes its color
    // only when it can be taken.
    private (string Fill, string Edge, string Ink) Colors() => (Kind, IsEnabled, IsHovered || IsHeld) switch
    {
        (ButtonKind.Primary, false, _) => ("DvBg2", "DvLine", "DvText3"),
        (ButtonKind.Primary, true, true) => ("DvEmber", "DvText", "DvOnAccent"),
        (ButtonKind.Primary, true, false) => ("DvEmber", "DvEmber", "DvOnAccent"),
        (_, false, _) => ("DvBg2", "DvLine", "DvText3"),
        (ButtonKind.Danger, true, true) => ("DvBg3", "DvDanger", "DvDanger"),
        (ButtonKind.Danger, true, false) => ("DvBg2", "DvLine", "DvDanger"),
        (_, true, true) => ("DvBg3", "DvEdge", "DvText"),
        _ => ("DvBg2", "DvLine", "DvText"),
    };

    #endregion
}
