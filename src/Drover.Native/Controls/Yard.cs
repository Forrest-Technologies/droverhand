namespace Drover.Native.Controls;

/// <summary>
/// The yard: the faint texture behind the working area, dots, lines or a grid, or nothing, as the theme says. It
/// fills whatever it is given and sits behind the content; lists and panels stay plain.
/// </summary>
public sealed class Yard : SKCanvasElement
{
    #region Private Fields

    private static (YardTexture Texture, int Step, float Weight, SKColor Color, SKShader Shader)? tile;

    #endregion

    #region Constructors

    public Yard()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        this.WhenShownOrRethemed(Invalidate);
    }

    #endregion

    #region Properties

    /// <summary>The texture and step this yard was last drawn with, which the screen checks read.</summary>
    internal (YardTexture Texture, double Step) Drawn { get; private set; }

    #endregion

    #region Private Methods

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        var texture = ThemeTokens.Current.Surfaces.Texture;
        var stepValue = Tokens.Number("DvGridStep");
        Drawn = (texture, stepValue);
        if (texture is YardTexture.None || area.Width <= 0 || area.Height <= 0)
        {
            return;
        }

        var step = Math.Max(1, (int)Math.Round(stepValue));
        var weight = (float)Tokens.Number("DvBorder");
        var color = Tokens.Color(this, "DvYardDot").ToSkia();
        using var paint = new SKPaint { Shader = TileShader(texture, step, weight, color) };
        canvas.DrawRect(0, 0, (float)area.Width, (float)area.Height, paint);
    }

    private static SKShader TileShader(YardTexture texture, int step, float weight, SKColor color)
    {
        if (tile is { } cached && cached.Texture == texture && cached.Step == step && cached.Weight == weight && cached.Color == color)
        {
            return cached.Shader;
        }

        tile?.Shader.Dispose();
        using var bitmap = new SKBitmap(step, step, SKColorType.Rgba8888, SKAlphaType.Premul);
        using var canvas = new SKCanvas(bitmap);
        canvas.Clear(SKColor.Empty);
        using var paint = new SKPaint { Color = color, IsAntialias = true };

        if (texture is YardTexture.Dots)
        {
            var center = step / 2f;
            canvas.DrawCircle(center, center, weight, paint);
        }
        else
        {
            canvas.DrawRect(0, step - weight, step, weight, paint);
            if (texture is YardTexture.Grid)
            {
                canvas.DrawRect(step - weight, 0, weight, step, paint);
            }
        }

        var shader = SKShader.CreateBitmap(bitmap, SKShaderTileMode.Repeat, SKShaderTileMode.Repeat);
        tile = (texture, step, weight, color, shader);
        return shader;
    }

    #endregion
}
