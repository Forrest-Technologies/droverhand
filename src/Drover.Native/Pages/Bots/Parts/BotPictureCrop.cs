namespace Drover.Native.Pages;

/// <summary>Makes one clean centre crop for the bot editor's square crop dialog.</summary>
internal static class BotPictureCrop
{
    #region Public Methods

    public static byte[]? Png(byte[] source, double zoom)
    {
        using var data = SKData.CreateCopy(source);
        using var codec = SKCodec.Create(data);
        using var bitmap = codec is null ? null : SKBitmap.Decode(codec);
        if (bitmap is null)
        {
            return null;
        }
        var square = Math.Max(1, (int)Math.Round(Math.Min(bitmap.Width, bitmap.Height) / Math.Clamp(zoom, 1, 3)));
        var edge = Math.Min(square, BotPicture.Edge);
        var left = (bitmap.Width - square) / 2;
        var top = (bitmap.Height - square) / 2;
        using var surface = SKSurface.Create(
            new SKImageInfo(edge, edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        if (surface is null)
        {
            return null;
        }

        surface.Canvas.Clear(SKColor.Empty);
        surface.Canvas.DrawBitmap(
            bitmap,
            new SKRect(left, top, left + square, top + square),
            new SKRect(0, 0, edge, edge),
            new SKSamplingOptions(SKCubicResampler.Mitchell));
        surface.Canvas.Flush();
        using var image = surface.Snapshot();
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded?.ToArray();
    }

    #endregion
}
