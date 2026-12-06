namespace Drover.Native.Controls;

/// <summary>
/// A short word about a state, in the interface's caption face on a quiet filled chip with the theme's control
/// corner. The words carry the meaning; the kind only colors them. It has no outline: an outlined pill reads as a
/// button, and a badge is not one.
/// </summary>
public sealed class Badge : Grid
{
    #region Private Fields

    private readonly Border pill = new();

    private readonly TextBlock words = Styles.Text(null, "DvTextCaption");

    #endregion

    #region Constructors

    public Badge()
    {
        HorizontalAlignment = HorizontalAlignment.Left;
        VerticalAlignment = VerticalAlignment.Center;
        pill.Child = words;
        pill.Padding = new(Tokens.Number("DvSpace2"), Tokens.Number("DvBorder"), Tokens.Number("DvSpace2"), Tokens.Number("DvBorder"));
        pill.CornerRadius = new(Tokens.Number("DvRadiusControl") / 2);
        words.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        Children.Add(pill);
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty TextProperty =
        Dp.Register<Badge, string>(nameof(Text), string.Empty, badge => badge.words.Text = badge.Text);

    public static readonly DependencyProperty KindProperty =
        Dp.Register<Badge, BadgeKind>(nameof(Kind), BadgeKind.Neutral, badge => badge.Paint());

    public static readonly DependencyProperty WrapsProperty = Dp.Register<Badge, bool>(
        nameof(Wraps), false, badge => badge.words.TextWrapping = badge.Wraps ? TextWrapping.Wrap : TextWrapping.NoWrap);

    public string Text
    {
        get => (string)GetValue(TextProperty);
        set => SetValue(TextProperty, value);
    }

    public BadgeKind Kind
    {
        get => (BadgeKind)GetValue(KindProperty);
        set => SetValue(KindProperty, value);
    }

    /// <summary>Lets the words wrap, for a badge in a narrow lane. A badge keeps to one line otherwise.</summary>
    public bool Wraps
    {
        get => (bool)GetValue(WrapsProperty);
        set => SetValue(WrapsProperty, value);
    }

    #endregion

    #region Private Methods

    private void Paint()
    {
        var ink = Kind switch
        {
            BadgeKind.Live => "DvIon",
            BadgeKind.Ok => "DvOk",
            BadgeKind.Warn => "DvWarn",
            BadgeKind.Danger => "DvDanger",
            _ => "DvText2",
        };

        pill.Background = Tokens.Brush(this, "DvBg3");
        words.Foreground = Tokens.Brush(this, ink);
        words.TextWrapping = Wraps ? TextWrapping.Wrap : TextWrapping.NoWrap;
    }

    #endregion
}
