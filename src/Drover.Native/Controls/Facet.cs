namespace Drover.Native.Controls;

/// <summary>
/// The frame: a surface with the corners of the theme in use. This is the one place corners are drawn. A faceted
/// theme cuts two corners, top left and bottom right, echoing the bot heads; a square theme rounds all four by a
/// small radius and a rounded theme by a large one, up to half the frame's height; a ticked theme leaves the rectangle and marks the same two corners with ticks, which cross out
/// past the corner as registration marks when the theme says so. Controls take the control size and larger frames
/// the frame size. It is a panel: whatever is put in it sits on the surface. A clipped frame cannot show a ring
/// outside itself, so its focus ring is drawn inside the edge.
/// </summary>
public sealed class Facet : Grid
{
    #region Private Fields

    private const int EveryCell = 64;

    private readonly Surface backdrop;

    private Thickness appliedMargin;

    private bool marginSet;

    #endregion

    #region Constructors

    public Facet()
    {
        // One Skia surface sits behind the content, asks for no room of its own, and redraws when size, theme, or
        // frame properties change.
        backdrop = new(this);
        SetRowSpan(backdrop, EveryCell);
        SetColumnSpan(backdrop, EveryCell);
        Children.Add(backdrop);

        SizeChanged += (_, _) => Draw();
        this.WhenShownOrRethemed(Draw);
    }

    #endregion

    #region Properties

    /// <summary>The corner language this frame was last drawn in, which the screen checks read.</summary>
    internal CornerLanguage DrawnCorners { get; private set; }

    /// <summary>
    /// The size of a cut, a tick or a radius this frame was last drawn with, which the screen checks read.
    /// </summary>
    internal double DrawnSize { get; private set; }

    public static readonly DependencyProperty RoleProperty =
        Dp.Register<Facet, FacetRole>(nameof(Role), FacetRole.Frame, facet => facet.Draw());

    public static readonly DependencyProperty CutProperty =
        Dp.Register<Facet, double>(nameof(Cut), double.NaN, facet => facet.Draw());

    public static readonly DependencyProperty FillProperty = Dp.Register<Facet, Brush?>(nameof(Fill), null, facet => facet.Draw());

    public static readonly DependencyProperty EdgeProperty = Dp.Register<Facet, Brush?>(nameof(Edge), null, facet => facet.Draw());

    public static readonly DependencyProperty RingProperty = Dp.Register<Facet, Brush?>(nameof(Ring), null, facet => facet.Draw());

    /// <summary>Whether this is a control or a larger frame, which decides the size of its corner.</summary>
    public FacetRole Role
    {
        get => (FacetRole)GetValue(RoleProperty);
        set => SetValue(RoleProperty, value);
    }

    /// <summary>
    /// The length of each cut corner of a faceted frame, when it is not the theme's for its role. Not a number
    /// until it is set: the frame then takes <c>DvCutS</c> as a control and <c>DvCut</c> as a larger frame.
    /// </summary>
    public double Cut
    {
        get => (double)GetValue(CutProperty);
        set => SetValue(CutProperty, value);
    }

    /// <summary>The surface. The panel color when not set.</summary>
    public Brush? Fill
    {
        get => (Brush?)GetValue(FillProperty);
        set => SetValue(FillProperty, value);
    }

    /// <summary>The one pixel line around the surface. The decorative line color when not set.</summary>
    public Brush? Edge
    {
        get => (Brush?)GetValue(EdgeProperty);
        set => SetValue(EdgeProperty, value);
    }

    /// <summary>The focus ring, drawn inside the edge while this is set.</summary>
    public Brush? Ring
    {
        get => (Brush?)GetValue(RingProperty);
        set => SetValue(RingProperty, value);
    }

    #endregion

    #region Private Methods

    private void Draw()
    {
        var corners = ThemeTokens.Current.Shape.Corners;
        var bleed = Bleed(corners);

        // The frame's padding is for what is put in it. The surface reaches the frame's own edge, plus any outside
        // registration ticks.
        var margin = new Thickness(
            -Padding.Left - bleed,
            -Padding.Top - bleed,
            -Padding.Right - bleed,
            -Padding.Bottom - bleed);
        if (!marginSet || appliedMargin != margin)
        {
            appliedMargin = margin;
            marginSet = true;
            backdrop.Margin = margin;
        }

        var cut = double.IsNaN(Cut) ? FrameOutline.CutOf(Role) : Cut;
        (DrawnCorners, DrawnSize) = (
            corners,
            corners is CornerLanguage.Square or CornerLanguage.Rounded ? FrameOutline.RadiusOf(Role) : cut);

        if (ActualWidth > 0 && ActualHeight > 0)
        {
            backdrop.Invalidate();
        }
    }

    private static double Bleed(CornerLanguage corners)
    {
        if (corners is not CornerLanguage.Ticked || !ThemeTokens.Current.Shape.Registration)
        {
            return 0;
        }

        return Tokens.Number("DvSpace1") + Tokens.Number("DvFocusWidth");
    }

    private void Render(SKCanvas canvas)
    {
        var width = (float)ActualWidth;
        var height = (float)ActualHeight;
        if (width <= 0 || height <= 0)
        {
            return;
        }

        var corners = ThemeTokens.Current.Shape.Corners;
        var border = (float)Tokens.Number("DvBorder");
        var focus = (float)Tokens.Number("DvFocusWidth");
        var cut = (float)(double.IsNaN(Cut) ? FrameOutline.CutOf(Role) : Cut);
        var radius = (float)FrameOutline.RadiusOf(Role);
        var bleed = (float)Bleed(corners);

        if (bleed > 0)
        {
            canvas.Save();
            canvas.Translate(bleed, bleed);
        }

        var fillColor = ColorOf(Fill ?? Tokens.Brush(this, "DvBg1"));
        var edgeColor = ColorOf(Edge ?? Tokens.Brush(this, "DvLine"));

        DrawShape(canvas, corners, width, height, border / 2f, cut, radius, fillColor, edgeColor, border);

        if (Ring is not null)
        {
            var ringColor = ColorOf(Ring);
            if (ringColor.Alpha > 0)
            {
                DrawShape(canvas, corners, width, height, focus / 2f, cut, radius, SKColor.Empty, ringColor, focus);
            }
        }

        if (corners is CornerLanguage.Ticked)
        {
            DrawTicks(canvas, width, height, focus);
        }

        if (bleed > 0)
        {
            canvas.Restore();
        }
    }

    private static SKColor ColorOf(Brush? brush) =>
        brush is SolidColorBrush solid ? solid.Color.ToSkia() : SKColor.Empty;

    private static void DrawShape(
        SKCanvas canvas,
        CornerLanguage corners,
        float width,
        float height,
        float inset,
        float cut,
        float radius,
        SKColor fill,
        SKColor stroke,
        float strokeWidth)
    {
        if (fill.Alpha == 0 && (stroke.Alpha == 0 || strokeWidth <= 0))
        {
            return;
        }

        if (corners is CornerLanguage.Faceted)
        {
            using var path = CutPath(width, height, inset, cut);
            PaintPath(canvas, path, fill, stroke, strokeWidth);
            return;
        }

        var rect = new SKRect(inset, inset, Math.Max(inset, width - inset), Math.Max(inset, height - inset));
        var round = corners is CornerLanguage.Square or CornerLanguage.Rounded
            ? Math.Max(0f, Math.Min(radius - inset, Math.Min(width, height) / 2f))
            : 0f;

        if (fill.Alpha > 0)
        {
            using var fillPaint = new SKPaint { Style = SKPaintStyle.Fill, Color = fill, IsAntialias = true };
            if (round > 0)
            {
                canvas.DrawRoundRect(rect, round, round, fillPaint);
            }
            else
            {
                canvas.DrawRect(rect, fillPaint);
            }
        }

        if (stroke.Alpha > 0 && strokeWidth > 0)
        {
            using var strokePaint = new SKPaint
            {
                Style = SKPaintStyle.Stroke,
                Color = stroke,
                StrokeWidth = strokeWidth,
                IsAntialias = true,
            };
            if (round > 0)
            {
                canvas.DrawRoundRect(rect, round, round, strokePaint);
            }
            else
            {
                canvas.DrawRect(rect, strokePaint);
            }
        }
    }

    private static SKPath CutPath(float width, float height, float inset, float cut)
    {
        using var builder = new SKPathBuilder();
        builder.MoveTo(cut, inset);
        builder.LineTo(width - inset, inset);
        builder.LineTo(width - inset, height - cut);
        builder.LineTo(width - cut, height - inset);
        builder.LineTo(inset, height - inset);
        builder.LineTo(inset, cut);
        builder.Close();
        return builder.Detach();
    }

    private static void PaintPath(SKCanvas canvas, SKPath path, SKColor fill, SKColor stroke, float strokeWidth)
    {
        if (fill.Alpha > 0)
        {
            using var fillPaint = new SKPaint { Style = SKPaintStyle.Fill, Color = fill, IsAntialias = true };
            canvas.DrawPath(path, fillPaint);
        }

        if (stroke.Alpha > 0 && strokeWidth > 0)
        {
            using var strokePaint = new SKPaint
            {
                Style = SKPaintStyle.Stroke,
                Color = stroke,
                StrokeWidth = strokeWidth,
                StrokeJoin = SKStrokeJoin.Miter,
                IsAntialias = true,
            };
            canvas.DrawPath(path, strokePaint);
        }
    }

    // A tick is an L of the theme's tick length at the top left and the bottom right. With registration marks the
    // L stands out past the corner instead of on it.
    private void DrawTicks(SKCanvas canvas, float width, float height, float thickness)
    {
        var length = (float)FrameOutline.CutOf(Role);
        var outside = ThemeTokens.Current.Shape.Registration
            ? (float)Tokens.Number("DvSpace1") + (thickness / 2f)
            : thickness / 2f;
        var tickColor = Tokens.Color(this, "DvText3").ToSkia();

        using var paint = new SKPaint
        {
            Style = SKPaintStyle.Stroke,
            Color = tickColor,
            StrokeWidth = thickness,
            StrokeJoin = SKStrokeJoin.Miter,
            IsAntialias = true,
        };
        using var builder = new SKPathBuilder();
        builder.MoveTo(-outside, length - outside);
        builder.LineTo(-outside, -outside);
        builder.LineTo(length - outside, -outside);
        builder.MoveTo(width + outside, height - length + outside);
        builder.LineTo(width + outside, height + outside);
        builder.LineTo(width - length + outside, height + outside);
        using var path = builder.Detach();
        canvas.DrawPath(path, paint);
    }

    #endregion

    #region Nested Types

    private sealed class Surface : SKCanvasElement
    {
        #region Private Fields

        private readonly Facet owner;

        #endregion

        #region Constructors

        public Surface(Facet owner)
        {
            this.owner = owner;
            // The surface only paints the frame. Hits belong to the controls put in the facet, including those that
            // sit in the padding the surface bleeds into with its negative margin.
            IsHitTestVisible = false;
        }

        #endregion

        #region Overrides

        protected override void RenderOverride(SKCanvas canvas, Size area) => owner.Render(canvas);

        #endregion
    }

    #endregion
}
