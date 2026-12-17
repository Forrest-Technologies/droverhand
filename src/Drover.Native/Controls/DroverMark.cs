namespace Drover.Native.Controls;

/// <summary>The wordmark supplies the name in a header. The splash supplies its own accessible name.</summary>
public sealed class DroverMark : SKCanvasElement
{
    #region Private Fields

    private static readonly SKImage compact = ReadMark("Drover.Mark.png");

    private static readonly SKImage full = ReadMark("Drover.Splash.png");

    #endregion

    #region Constructors

    public DroverMark()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        Width = Height = Tokens.Number("DvMark");
    }

    #endregion

    #region Overrides

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        var mark = area.Width >= Tokens.Number("DvMarkSplash") ? full : compact;
        var bounds = new SKRect(0, 0, (float)area.Width, (float)area.Height);
        canvas.DrawImage(mark, bounds, new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear));
    }

    #endregion

    #region Private Methods

    private static SKImage ReadMark(string name)
    {
        using var stream = typeof(DroverMark).Assembly.GetManifestResourceStream(name)
            ?? throw new InvalidOperationException($"Missing app mark {name}.");
        return SKImage.FromEncodedData(stream);
    }

    #endregion
}
