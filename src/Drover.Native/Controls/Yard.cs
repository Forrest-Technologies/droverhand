namespace Drover.Native.Controls;

/// <summary>
/// The yard: the faint texture behind the working area, dots, lines or a grid, or nothing. The device can override the theme. It
/// fills whatever it is given and sits behind the content; lists and panels stay plain.
/// </summary>
public sealed class Yard : SKCanvasElement
{
    #region Private Fields

    private static (YardTexture Texture, int Step, float Weight, SKColor Color, SKShader Shader)? tile;

    private Action? stopMotion;

    private byte opacity = byte.MaxValue;

    private readonly ThemeModel theme = ((App)Application.Current).Services.GetRequiredService<ThemeModel>();

    #endregion

    #region Constructors

    public Yard()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        Loaded += (_, _) =>
        {
            theme.PropertyChanged += ThemeChanged;
            Refresh();
        };
        Unloaded += (_, _) =>
        {
            theme.PropertyChanged -= ThemeChanged;
            stopMotion?.Invoke();
            stopMotion = null;
        };
        ActualThemeChanged += (_, _) => Invalidate();
    }

    #endregion

    #region Properties

    /// <summary>The texture and step this yard was last drawn with, which the screen checks read.</summary>
    internal (YardTexture Texture, double Step) Drawn { get; private set; }

    #endregion

    #region Private Methods

    private void ThemeChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (change.PropertyName is nameof(ThemeModel.Background) or nameof(ThemeModel.Choice) or nameof(ThemeModel.Theme))
        {
            Refresh();
        }
    }

    private void Refresh()
    {
        stopMotion?.Invoke();
        opacity = byte.MaxValue;
        stopMotion = Motion.AnimateBackground(theme.Background, alpha =>
        {
            opacity = alpha;
            Invalidate();
        });
        Invalidate();
    }

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        var texture = theme.Background.Texture(ThemeTokens.Current.Surfaces.Texture);
        var stepValue = Tokens.Number("DvGridStep");
        Drawn = (texture, stepValue);
        if (texture is YardTexture.None || area.Width <= 0 || area.Height <= 0)
        {
            return;
        }

        var step = Math.Max(1, (int)Math.Round(stepValue));
        var weight = (float)Tokens.Number("DvBorder");
        var color = theme.Background is WorkspaceBackground.Theme
            ? Tokens.Color(this, "DvYardDot").ToSkia()
            : Tokens.Color(this, "DvLine").ToSkia().WithAlpha((byte)(byte.MaxValue *
                (texture is YardTexture.Dots ? 0.65 : 0.35)));
        using var paint = new SKPaint
        {
            Shader = TileShader(texture, step, weight, color),
            Color = color.WithAlpha(opacity),
        };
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
