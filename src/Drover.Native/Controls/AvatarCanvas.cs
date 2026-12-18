namespace Drover.Native.Controls;

/// <summary>Draws a bot's character on its 64 unit grid, and moves its visor while the bot works.</summary>
internal sealed class AvatarCanvas : SKCanvasElement
{
    #region Private Fields

    private const float Grid = 64;

    // Keep the lifted eyes legible at the low point of the thinking breath.
    private const double Dim = 0.65;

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

        if (!unchanged)
        {
            elapsed.Reset();
        }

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
        var white = Tokens.Color(this, "DvOnHead").ToRgb();
        var dark = Tokens.Color(this, "DvVisor").ToRgb();
        var palette = PortraitColors.From(head, white, dark);
        var geometry = EnsureCompiled();
        canvas.Save();
        canvas.Scale((float)Math.Min(area.Width, area.Height) / Grid);
        if (size >= 96)
        {
            DrawBody(canvas, palette);
            canvas.Translate(6.4f, 0);
            canvas.Scale(0.8f);
        }
        else
        {
            canvas.Translate(0, 3);
        }

        canvas.RotateDegrees(look.Tilt, 32, 34);
        DrawCrown(canvas, geometry, palette);
        DrawShell(canvas, geometry, palette);
        DrawVisor(canvas, geometry.VisorBand, palette);
        canvas.Restore();
    }

    private void DrawBody(SKCanvas canvas, PortraitColors colors)
    {
        using var paint = new SKPaint { Color = colors.Shade, IsAntialias = true };
        canvas.DrawRoundRect(14, 36, 36, 27, 13, 13, paint);
        paint.Color = colors.Shell;
        canvas.DrawRoundRect(19, 43, 26, 19, 8, 8, paint);
        using var sleeves = SKShader.CreateLinearGradient(
            new(32, 46), new(32, 60), [colors.Light, colors.Shell], SKShaderTileMode.Clamp);
        paint.Shader = sleeves;
        canvas.DrawOval(13, 53, 5, 7, paint);
        canvas.DrawOval(51, 53, 5, 7, paint);
        paint.Shader = null;
        paint.Color = colors.Dark;
        switch (look.Family)
        {
            case BotFamily.Beacon:
                paint.Color = colors.Shade;
                canvas.DrawRoundRect(16, 41, 32, 10, 5, 5, paint);
                paint.Color = colors.Dark;
                canvas.DrawCircle(32, 51, 6, paint);
                paint.Color = colors.Light;
                canvas.DrawCircle(32, 51, 4.5f, paint);
                paint.Color = colors.Shade;
                using (var needle = SKPath.ParseSvgPathData("M34 47L33 52L30 55L31 50Z"))
                {
                    canvas.DrawPath(needle, paint);
                }
                break;
            case BotFamily.Fox:
                paint.StrokeWidth = 2;
                canvas.DrawLine(21, 43, 26, 54, paint);
                canvas.DrawLine(43, 43, 38, 54, paint);
                canvas.DrawRoundRect(19, 50, 26, 9, 4, 4, paint);
                DrawLens(canvas, 25, colors, paint);
                DrawLens(canvas, 39, colors, paint);
                break;
            case BotFamily.Sprout:
                DrawBookPage(canvas, colors, paint);
                canvas.Save();
                canvas.Scale(-1, 1, 32, 0);
                DrawBookPage(canvas, colors, paint);
                canvas.Restore();
                break;
            case BotFamily.Orbit:
                canvas.DrawRoundRect(22, 48, 20, 9, 4, 4, paint);
                paint.Color = colors.Shell;
                canvas.DrawCircle(28, 52.5f, 1.5f, paint);
                canvas.DrawCircle(32, 52.5f, 1.5f, paint);
                canvas.DrawCircle(36, 52.5f, 1.5f, paint);
                break;
        }
    }

    private static void DrawLens(SKCanvas canvas, float x, PortraitColors colors, SKPaint paint)
    {
        paint.Color = colors.Dark;
        canvas.DrawCircle(x, 55, 6, paint);
        paint.Color = colors.Shell;
        canvas.DrawCircle(x, 55, 4.5f, paint);
        paint.Color = colors.Shade;
        canvas.DrawCircle(x, 55, 3.5f, paint);
        paint.Color = colors.White;
        canvas.DrawCircle(x - 1, 54, 1.3f, paint);
    }

    private static void DrawBookPage(SKCanvas canvas, PortraitColors colors, SKPaint paint)
    {
        canvas.Save();
        canvas.Translate(32, 50);
        canvas.Skew(0, 0.22f);
        paint.Color = colors.Shade;
        canvas.DrawRoundRect(-15, 0, 15, 13, 1, 1, paint);
        paint.Color = colors.White;
        canvas.DrawRoundRect(-14, -1, 13.7f, 12, 1, 1, paint);
        paint.Color = colors.Shell;
        canvas.DrawRect(-11, 2, 8, 1, paint);
        canvas.DrawRect(-11, 5, 6, 1, paint);
        canvas.Restore();
        paint.Color = colors.Light;
        canvas.DrawCircle(17, 55, 4, paint);
    }

    private void DrawCrown(SKCanvas canvas, CompiledLook geometry, PortraitColors colors)
    {
        var crown = look.Family is BotFamily.Sprout
            ? PortraitColors.ShellColor(Tokens.Color(this, "DvHead5").ToRgb()).ToSkia()
            : colors.Shell;
        using var paint = new SKPaint { IsAntialias = true, StrokeCap = SKStrokeCap.Round };
        foreach (var part in geometry.Top)
        {
            paint.Style = SKPaintStyle.Fill;
            paint.Color = crown;
            switch (part.Class)
            {
                case "stem":
                    paint.Style = SKPaintStyle.Stroke;
                    paint.StrokeWidth = size <= 32 ? 4 : 3;
                    paint.Color = colors.Shade;
                    break;
                case "shade":
                    paint.Color = colors.Shade;
                    break;
                case "vein":
                case "glint":
                case "shine":
                    if (size <= 32)
                    {
                        continue;
                    }

                    paint.Style = part.Class == "shine" ? SKPaintStyle.Fill : SKPaintStyle.Stroke;
                    paint.Color = part.Class == "vein" ? colors.Shade : colors.White;
                    paint.StrokeWidth = 1.6f;
                    break;
            }

            canvas.DrawPath(part.Path, paint);
        }
    }

    private void DrawShell(SKCanvas canvas, CompiledLook geometry, PortraitColors colors)
    {
        using var paint = new SKPaint { Color = colors.Shade, IsAntialias = true };
        if (look.Family is not BotFamily.Fox)
        {
            canvas.DrawRoundRect(1, 27, 11, 16, 5, 5, paint);
            canvas.DrawRoundRect(52, 27, 11, 16, 5, 5, paint);
            paint.Color = colors.Light;
            canvas.DrawRoundRect(2, 30, 3, 9, 1.5f, 1.5f, paint);
            canvas.DrawRoundRect(59, 30, 3, 9, 1.5f, 1.5f, paint);
        }

        paint.Color = colors.Shade;
        canvas.Save();
        canvas.Translate(0, 1.8f);
        canvas.DrawPath(geometry.Head, paint);
        canvas.Restore();
        using var shell = SKShader.CreateLinearGradient(
            new(30, 12), new(34, 54), [colors.Light, colors.Shell, colors.Shell], SKShaderTileMode.Clamp);
        paint.Shader = shell;
        canvas.DrawPath(geometry.Head, paint);
        paint.Shader = null;
        canvas.Save();
        canvas.ClipPath(geometry.Head, SKClipOperation.Intersect, antialias: true);
        paint.Color = colors.White;
        if (look.WhiteCap)
        {
            canvas.DrawOval(32, 13, 24, 12, paint);
        }
        else if (look.WhiteChin)
        {
            canvas.DrawOval(32, 54, 23, 12, paint);
        }

        if (size >= 48)
        {
            paint.Color = look.WhiteCap ? colors.Shell : colors.White;
            paint.StrokeWidth = (float)Tokens.Number("DvCharacterLine") * 0.72f;
            paint.StrokeCap = SKStrokeCap.Round;
            foreach (var part in geometry.Mark)
            {
                paint.Style = part.Class == "glint" ? SKPaintStyle.Stroke : SKPaintStyle.Fill;
                canvas.DrawPath(part.Path, paint);
            }
        }

        canvas.Restore();
        paint.Style = SKPaintStyle.Stroke;
        paint.StrokeWidth = 3;
        paint.Color = colors.Shade;
        canvas.DrawPath(geometry.VisorBand, paint);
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

    private void DrawVisor(SKCanvas canvas, SKPath band, PortraitColors colors)
    {
        canvas.Save();
        canvas.ClipPath(band, SKClipOperation.Intersect, antialias: true);
        var lit = Tokens.Color(this, "DvVisorLit").ToSkia();
        var ink = colors.Dark;
        switch (state)
        {
            case AvatarState.Thinking:
                canvas.DrawColor(colors.Shade);
                canvas.DrawColor(lit.WithAlpha((byte)(255 * Breath())), SKBlendMode.SrcOver);
                break;
            case AvatarState.Talking:
            case AvatarState.Writing:
                canvas.DrawColor(lit);
                break;
            case AvatarState.Tool:
                canvas.DrawColor(colors.Dark);
                canvas.DrawColor(lit.WithAlpha(DimmedAlpha), SKBlendMode.SrcOver);
                using (var bar = new SKPaint { Color = colors.White })
                {
                    canvas.DrawRect(Sweep(), 0, SweepWidth, Grid, bar);
                }

                break;
            case AvatarState.Failed:
                canvas.DrawColor(Tokens.Color(this, "DvVisorFailed").ToSkia());
                break;
            default:
                canvas.DrawColor(colors.Dark);
                if (size >= 48)
                {
                    using var glass = SKShader.CreateLinearGradient(
                        new(32, 20), new(32, 46), [colors.Reflection, colors.Dark], SKShaderTileMode.Clamp);
                    using var shine = new SKPaint { Shader = glass, IsAntialias = true };
                    canvas.DrawPath(band, shine);
                    shine.Shader = null;
                    shine.Color = colors.White.WithAlpha(35);
                    canvas.DrawOval(26, 23, 13, 3, shine);
                }

                ink = state is AvatarState.Listening ? lit : colors.Eyes;
                break;
        }

        DrawExpression(canvas, ink);
        if (ThemeTokens.Current.Characters.Visor is VisorStyle.Outlined)
        {
            DrawEdge(canvas, band);
        }

        canvas.Restore();
    }

    private void DrawExpression(SKCanvas canvas, SKColor ink)
    {
        using var paint = new SKPaint
        {
            Color = ink,
            IsAntialias = true,
            StrokeCap = SKStrokeCap.Round,
            StrokeWidth = size <= 32 ? 4 : (float)Tokens.Number("DvCharacterLine"),
        };
        var rest = state is AvatarState.Rest or AvatarState.Talking;
        var eyes = rest ? look.Eyes : BotEyes.Round;
        var y = state is AvatarState.Thinking or AvatarState.Talking ? 31.5f : 34;
        var closed = state is AvatarState.Idle or AvatarState.Failed or AvatarState.Sorry;
        var smile = eyes is BotEyes.Smiling or BotEyes.Winking || state is AvatarState.Excited;
        var raised = eyes is BotEyes.Curious || state is AvatarState.Curious;
        DrawEye(canvas, paint, 32 - look.EyeSpacing, y, closed, smile);
        DrawEye(canvas, paint, 32 + look.EyeSpacing, raised ? y - 2.5f : y,
            closed || state is AvatarState.Waiting || eyes is BotEyes.Winking, eyes is not BotEyes.Winking && smile);

        paint.Style = SKPaintStyle.Stroke;
        if (state is AvatarState.Talking)
        {
            paint.StrokeWidth = 2;
            canvas.DrawLine(28, 39, 28, 41, paint);
            canvas.DrawLine(32, 37, 32, 42, paint);
            canvas.DrawLine(36, 39, 36, 41, paint);
        }
        else if (size >= 48 && rest)
        {
            paint.StrokeWidth = 1.7f;
            canvas.DrawArc(new(29, 36, 35, 41), 20, 140, false, paint);
        }
    }

    private void DrawEye(SKCanvas canvas, SKPaint paint, float x, float y, bool closed, bool smile)
    {
        paint.Style = SKPaintStyle.Stroke;
        if (closed)
        {
            canvas.DrawLine(x - 3, y, x + 3, y, paint);
        }
        else if (smile)
        {
            canvas.DrawArc(new(x - 3.6f, y - 2, x + 3.6f, y + 5), 185, 170, false, paint);
        }
        else
        {
            paint.Style = SKPaintStyle.Fill;
            canvas.DrawOval(x, y, size <= 32 ? 3.4f : 2.6f, state is AvatarState.Listening ? 6 : 4.3f, paint);
        }
    }

    // A theme without bloom draws the visor's edge so it reads without light: lit while the bot works, pale at rest.
    private void DrawEdge(SKCanvas canvas, SKPath band)
    {
        var working = state is AvatarState.Thinking or AvatarState.Writing or AvatarState.Talking or AvatarState.Tool;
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

    private readonly record struct PortraitColors(
        SKColor Shade, SKColor Shell, SKColor Light, SKColor White, SKColor Dark, SKColor Eyes, SKColor Reflection)
    {
        public static Rgb ShellColor(Rgb head)
        {
            var (lightness, chroma, angle) = head.ToOklch();
            return Rgb.FromOklch(lightness + 0.26, chroma * 1.75, angle);
        }

        public static PortraitColors From(Rgb head, Rgb white, Rgb dark)
        {
            var shell = ShellColor(head);
            var light = shell.MixWith(white, 0.53 - ThemeTokens.Current.Characters.Facet);
            return new(head.ToSkia(), shell.ToSkia(), light.ToSkia(), white.ToSkia(), dark.ToSkia(),
                shell.MixWith(white, 0.72).ToSkia(), dark.MixWith(head, 0.62).ToSkia());
        }
    }

    private sealed record CompiledPart(SKPath Path, string? Class);

    private sealed class CompiledLook : IDisposable
    {
        #region Constructors

        private CompiledLook(
            BotLook look,
            SKPath head,
            SKPath visorBand,
            IReadOnlyList<CompiledPart> top,
            IReadOnlyList<CompiledPart> mark) =>
            (Look, Head, VisorBand, Top, Mark) = (look, head, visorBand, top, mark);

        #endregion

        #region Properties

        public BotLook Look { get; }

        public SKPath Head { get; }

        public SKPath VisorBand { get; }

        public IReadOnlyList<CompiledPart> Top { get; }

        public IReadOnlyList<CompiledPart> Mark { get; }

        #endregion

        #region Public Methods

        public static CompiledLook From(BotLook look)
        {
            var head = SKPath.ParseSvgPathData(look.Head);
            var band = ShapePainter.Outline(SvgParts.Read(look.Visor));
            var top = CompileParts(look.Top);
            var mark = CompileParts(look.Mark);
            return new(look, head, band, top, mark);
        }

        public void Dispose()
        {
            Head.Dispose();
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
