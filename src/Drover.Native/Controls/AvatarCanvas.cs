namespace Drover.Native.Controls;

/// <summary>Draws a bot's character on its 64 unit grid, and moves its visor while the bot works.</summary>
internal sealed class AvatarCanvas : SKCanvasElement
{
    #region Private Fields

    private const float Grid = 64;

    private const int SmallestSizeWithDetail = 24;

    private const double Dim = 0.35;

    // An outlined visor's edge: its width on the 64 unit grid, and its strength.
    private const float EdgeWidth = 1.6f;

    private const byte EdgeAlpha = 230;

    // The visor's light at 45 percent while a tool runs, so the bar crossing it stands out.
    private const byte DimmedAlpha = 115;

    private const float SweepWidth = 16;

    // The bar crosses from a quarter of the grid before the visor to a tenth past it, and rests at two fifths.
    private const float SweepFrom = -0.25f * Grid;

    private const float SweepTo = 1.1f * Grid;

    private const float SweepAtRest = 0.4f * Grid;

    private static readonly TimeSpan frame = TimeSpan.FromMilliseconds(33);

    private readonly DispatcherTimer clock = new() { Interval = frame };

    private readonly System.Diagnostics.Stopwatch elapsed = new();

    private BotLook look = BotLook.From(0);

    private int hue;

    private int size = 32;

    private AvatarState state;

    private bool initialized;

    private ElementTheme drawnTheme;

    private CompiledLook? compiled;

    #endregion

    #region Constructors

    public AvatarCanvas()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        clock.Tick += (_, _) => Tick();
        Unloaded += (_, _) => ClearCompiled();
    }

    #endregion

    #region Public Methods

    public void Show(BotLook character, int hueStep, int edge, AvatarState doing)
    {
        var unchanged = initialized && look == character && hue == hueStep && size == edge && state == doing;
        if (unchanged && drawnTheme == ActualTheme && (clock.IsEnabled || !Moves(doing)))
        {
            return;
        }

        initialized = true;
        drawnTheme = ActualTheme;
        if (look != character)
        {
            ClearCompiled();
        }

        (look, hue, size, state) = (character, hueStep, edge, doing);

        if (Moves(state))
        {
            elapsed.Start();
            clock.Start();
        }
        else
        {
            StopMoving();
        }

        Invalidate();
    }

    public void StopMoving()
    {
        clock.Stop();
        elapsed.Stop();
    }

    #endregion

    #region Drawing

    // A fading theme has one fade to draw, and the clock ends with it.
    private void Tick()
    {
        Invalidate();
        if (Motion.Fades && elapsed.Elapsed >= Motion.FadeTime)
        {
            StopMoving();
        }
    }

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        var head = Tokens.Color(this, $"DvHead{hue}").ToRgb();
        var onHead = Tokens.Color(this, "DvOnHead").ToRgb();
        var visor = Tokens.Color(this, "DvVisor").ToRgb();
        var topColor = head.MixWith(visor, 0.78).ToSkia();
        var markColor = head.MixWith(onHead, 0.40).ToSkia();
        var showsDetail = size >= SmallestSizeWithDetail;
        var geometry = EnsureCompiled();

        canvas.Scale((float)area.Width / Grid);
        canvas.RotateDegrees(look.Tilt, 32, 36);

        if (showsDetail)
        {
            DrawParts(canvas, geometry.Top, topColor, markColor);
        }

        using (var paint = new SKPaint { Color = head.ToSkia(), IsAntialias = true })
        {
            canvas.DrawPath(geometry.Head, paint);
        }

        canvas.Save();
        canvas.ClipPath(geometry.Head, SKClipOperation.Intersect, antialias: true);
        var facetAlpha = (byte)Math.Round(Tokens.Number("DvCharacterFacet") * byte.MaxValue);
        using (var facet = new SKPaint { Color = onHead.ToSkia().WithAlpha(facetAlpha) })
        {
            canvas.DrawRect(0, 0, Grid / 2, Grid, facet);
        }

        if (showsDetail)
        {
            DrawParts(canvas, geometry.Mark, markColor, markColor);
        }

        canvas.Restore();
        DrawVisor(canvas, geometry, visor.ToSkia());
    }

    private CompiledLook EnsureCompiled()
    {
        if (compiled is not null && compiled.Look == look)
        {
            return compiled;
        }

        ClearCompiled();
        return compiled = CompiledLook.From(look);
    }

    // Only a live state moves, and only while motion is wanted. Nothing loops at rest. A theme that fades its
    // states gives thinking one fade up and holds a running tool still.
    private static bool Moves(AvatarState doing) =>
        Motion.Loops
            ? doing is AvatarState.Thinking or AvatarState.Tool
            : Motion.Fades && doing is AvatarState.Thinking;

    private void ClearCompiled()
    {
        compiled?.Dispose();
        compiled = null;
    }

    // A part drawn as a line takes its color as a stroke; a dot on a top takes the lighter color.
    private static void DrawParts(SKCanvas canvas, IReadOnlyList<CompiledPart> parts, SKColor color, SKColor dotColor)
    {
        foreach (var part in parts)
        {
            switch (part.Class)
            {
                case "dv-character-line":
                    using (var stroke = new SKPaint
                    {
                        Style = SKPaintStyle.Stroke,
                        Color = color,
                        StrokeWidth = (float)Tokens.Number("DvCharacterLine"),
                        StrokeCap = SKStrokeCap.Round,
                        StrokeJoin = SKStrokeJoin.Round,
                        IsAntialias = true,
                    })
                    {
                        canvas.DrawPath(part.Path, stroke);
                    }

                    break;
                case "dv-character-dot":
                    using (var dot = new SKPaint { Style = SKPaintStyle.Fill, Color = dotColor, IsAntialias = true })
                    {
                        canvas.DrawPath(part.Path, dot);
                    }

                    break;
                default:
                    using (var fill = new SKPaint { Style = SKPaintStyle.Fill, Color = color, IsAntialias = true })
                    {
                        canvas.DrawPath(part.Path, fill);
                    }

                    break;
            }
        }
    }

    private void DrawVisor(SKCanvas canvas, CompiledLook geometry, SKColor dark)
    {
        canvas.Save();
        canvas.ClipPath(geometry.InnerHead, SKClipOperation.Intersect, antialias: true);
        canvas.ClipPath(geometry.VisorBand, SKClipOperation.Intersect, antialias: true);
        canvas.DrawColor(dark);

        var lit = Tokens.Color(this, "DvVisorLit").ToSkia();
        switch (state)
        {
            case AvatarState.Thinking:
                canvas.DrawColor(lit.WithAlpha((byte)(255 * Breath())), SKBlendMode.SrcOver);
                break;
            case AvatarState.Writing:
                canvas.DrawColor(lit, SKBlendMode.SrcOver);
                break;
            case AvatarState.Tool:
                canvas.DrawColor(lit.WithAlpha(DimmedAlpha), SKBlendMode.SrcOver);
                using (var bar = new SKPaint { Color = Tokens.Color(this, "DvOnHead").ToSkia() })
                {
                    canvas.DrawRect(Sweep(), 0, SweepWidth, Grid, bar);
                }

                break;
            case AvatarState.Failed:
                canvas.DrawColor(Tokens.Color(this, "DvVisorFailed").ToSkia(), SKBlendMode.SrcOver);
                break;
        }

        if (ThemeTokens.Current.Characters.Visor is VisorStyle.Outlined)
        {
            DrawEdge(canvas, geometry.VisorBand);
        }

        canvas.Restore();
    }

    // A theme without bloom draws the visor's edge so it reads without light: lit while the bot works, pale at rest.
    private void DrawEdge(SKCanvas canvas, SKPath band)
    {
        var working = state is AvatarState.Thinking or AvatarState.Writing or AvatarState.Tool;
        var edge = Tokens.Color(this, working ? "DvVisorLit" : "DvOnHead").ToSkia();
        using var stroke = new SKPaint
        {
            Style = SKPaintStyle.Stroke,
            StrokeWidth = EdgeWidth,
            Color = edge.WithAlpha(EdgeAlpha),
            IsAntialias = true,
        };
        canvas.DrawPath(band, stroke);
    }

    // A slow breath between dim and full, eased at both ends. Fully lit with reduced motion.
    private double Breath()
    {
        if (Motion.IsReduced)
        {
            return 1;
        }

        if (Motion.Fades)
        {
            var faded = Math.Min(1, elapsed.Elapsed.TotalMilliseconds / Motion.FadeTime.TotalMilliseconds);
            return Dim + ((1 - Dim) * faded);
        }

        var turn = elapsed.Elapsed.TotalMilliseconds / Tokens.Number("DvDurBreath") % 1;
        return Dim + ((1 - Dim) * (0.5 - (0.5 * Math.Cos(turn * 2 * Math.PI))));
    }

    // The bar's place on its way across. It holds still, on the visor, with reduced motion.
    private float Sweep()
    {
        if (!Motion.Loops)
        {
            return SweepAtRest;
        }

        var turn = (float)(elapsed.Elapsed.TotalMilliseconds / Tokens.Number("DvDurTravel") % 1);
        return SweepFrom + ((SweepTo - SweepFrom) * turn);
    }

    #endregion

    #region Nested Types

    private sealed record CompiledPart(SKPath Path, string? Class);

    private sealed class CompiledLook : IDisposable
    {
        #region Constructors

        private CompiledLook(
            BotLook look,
            SKPath head,
            SKPath innerHead,
            SKPath visorBand,
            IReadOnlyList<CompiledPart> top,
            IReadOnlyList<CompiledPart> mark) =>
            (Look, Head, InnerHead, VisorBand, Top, Mark) = (look, head, innerHead, visorBand, top, mark);

        #endregion

        #region Properties

        public BotLook Look { get; }

        public SKPath Head { get; }

        public SKPath InnerHead { get; }

        public SKPath VisorBand { get; }

        public IReadOnlyList<CompiledPart> Top { get; }

        public IReadOnlyList<CompiledPart> Mark { get; }

        #endregion

        #region Public Methods

        public static CompiledLook From(BotLook look)
        {
            var head = SKPath.ParseSvgPathData(look.Head);
            var inner = new SKPath(head);
            inner.Transform(SKMatrix.CreateScale(0.8f, 0.8f, 32, 32));
            var band = ShapePainter.Outline(SvgParts.Read(look.Visor));
            var top = CompileParts(look.Top);
            var mark = CompileParts(look.Mark);
            return new(look, head, inner, band, top, mark);
        }

        public void Dispose()
        {
            Head.Dispose();
            InnerHead.Dispose();
            VisorBand.Dispose();

            foreach (var part in Top)
            {
                part.Path.Dispose();
            }

            foreach (var part in Mark)
            {
                part.Path.Dispose();
            }
        }

        #endregion

        #region Private Methods

        private static List<CompiledPart> CompileParts(string markup) =>
            [.. SvgParts.Read(markup).Select(shape => new CompiledPart(ShapePainter.Outline(shape), shape.Class))];

        #endregion
    }

    #endregion
}


/// <summary>
/// Draws a bot's animated look and moves it. The sheet holds each pose once; the player says, for this moment, which
/// two poses the character is between and where its head is, and this draws them as one picture, so a pose becomes
/// the next and the head travels instead of one frame replacing another. The clock is here, in the avatar's own
/// animation file, and runs only while the player says the character moves.
/// </summary>
internal sealed class AvatarSheetCanvas : SKCanvasElement
{
    #region Private Fields

    private static readonly TimeSpan frame = TimeSpan.FromMilliseconds(16);

    // A tick that comes late, as after the app was out of sight, moves the character by no more than this.
    private static readonly TimeSpan longestStep = TimeSpan.FromMilliseconds(100);

    private static readonly SKSamplingOptions sampling = new(SKFilterMode.Linear, SKMipmapMode.Linear);

    private readonly DispatcherTimer clock = new() { Interval = frame };

    private readonly System.Diagnostics.Stopwatch sinceTick = new();

    private SpriteSheetBody? sheet;

    private SKImage? pixels;

    private SpriteSheetPlayer? player;

    private bool cutOut;

    private bool reduced;

    private int size;

    private AvatarState state;

    #endregion

    #region Constructors

    public AvatarSheetCanvas()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        clock.Tick += (_, _) => Tick();
    }

    #endregion

    #region Public Methods

    /// <summary>Shows the look in a state. The same look in a new state moves into it from where it is.</summary>
    public void Show(SpriteSheetBody description, SKImage picture, bool isCutOut, int edge, AvatarState doing)
    {
        var motionReduced = Motion.IsReduced;
        var sameLook = ReferenceEquals(description, sheet) && ReferenceEquals(picture, pixels) && player is not null;
        if (sameLook && doing == state && edge == size && motionReduced == reduced)
        {
            // Shown again as it was, as when the head comes back into view: the clock picks up where it stopped.
            Run();
            return;
        }

        if (!sameLook)
        {
            player = new SpriteSheetPlayer(description);
        }

        (sheet, pixels, cutOut, size, state, reduced) = (description, picture, isCutOut, edge, doing, motionReduced);
        player!.Show(doing, motionReduced, edge);
        Run();
        Invalidate();
    }

    public void Replay()
    {
        player?.Replay(state, Motion.IsReduced, size);
        Run();
        Invalidate();
    }

    public void Stop()
    {
        clock.Stop();
        sinceTick.Reset();
    }

    #endregion

    #region Drawing

    private void Run()
    {
        if (player is not { Moves: true })
        {
            Stop();
        }
        else if (!clock.IsEnabled)
        {
            sinceTick.Restart();
            clock.Start();
        }
    }

    private void Tick()
    {
        var passed = sinceTick.Elapsed;
        sinceTick.Restart();
        if (player?.Advance(passed < longestStep ? passed : longestStep) is true)
        {
            Invalidate();
        }

        if (player is not { Moves: true })
        {
            Stop();
        }
    }

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        if (sheet is null || pixels is null || player?.Current is not { } now)
        {
            return;
        }

        var edge = (float)Math.Min(area.Width, area.Height);
        canvas.Save();
        if (cutOut)
        {
            canvas.ClipRect(new SKRect(0, 0, edge, edge));
        }
        else
        {
            // A look that kept its background is a disc, as a picture is.
            using var disc = new SKRoundRect(new SKRect(0, 0, edge, edge), edge / 2);
            canvas.ClipRoundRect(disc, SKClipOperation.Intersect, antialias: true);
        }

        // The character is set from the middle of the frame's bottom edge, where its shoulders are, so a turn is a
        // tilt of the head and not a spin of the picture.
        canvas.Translate((0.5f + now.X) * edge, (1 + now.Y) * edge);
        canvas.RotateDegrees(now.Turn);
        canvas.Scale(now.Zoom);
        var place = new SKRect(-edge / 2, -edge, edge / 2, 0);
        if (now.Mix <= 0 || now.Frame == now.NextFrame)
        {
            DrawPose(canvas, now.Frame, place, 1, SKBlendMode.SrcOver);
        }
        else
        {
            // The two poses are added in a layer of their own, each at its share, so the parts they have in common
            // stay whole and only what differs between them changes.
            canvas.SaveLayer();
            DrawPose(canvas, now.Frame, place, 1 - now.Mix, SKBlendMode.Plus);
            DrawPose(canvas, now.NextFrame, place, now.Mix, SKBlendMode.Plus);
            canvas.Restore();
        }

        canvas.Restore();
    }

    private void DrawPose(SKCanvas canvas, int cell, SKRect place, float share, SKBlendMode blend)
    {
        if (sheet is null || pixels is null)
        {
            return;
        }

        var (width, height) = (Math.Max(1, sheet.FrameWidth), Math.Max(1, sheet.FrameHeight));
        var columns = Math.Max(1, pixels.Width / width);

        // Half a pixel in from the cell's edge, so the pose beside it never bleeds in when the head is drawn small.
        var source = SKRect.Create(cell % columns * width, cell / columns * height, width, height);
        source.Inflate(-0.5f, -0.5f);
        // A picture keeps its own colours whatever the paint's is; only the paint's strength is used.
        using var paint = new SKPaint { BlendMode = blend, IsAntialias = true };
        paint.Color = paint.Color.WithAlpha((byte)Math.Round(Math.Clamp(share, 0, 1) * byte.MaxValue));
        canvas.DrawImage(pixels, source, place, sampling, paint);
    }

    #endregion
}
