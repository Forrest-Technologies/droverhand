namespace Drover.Engine.Bots;

/// <summary>A bot picture checked and written again as one clean, square PNG.</summary>
internal static class AvatarImage
{
    #region Private Fields

    private const int MaxDimension = 32_768;

    private const long MaxPixels = 32_000_000;

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Public Methods

    public static AvatarImageResult Clean(
        ReadOnlyMemory<byte> source, int maxBytes, int maxDecodeEdge = MaxDimension)
    {
        if (source.Length > maxBytes)
        {
            return AvatarImageResult.Refuse(FileWords.TooLarge(source.Length, maxBytes));
        }

        using var data = SKData.CreateCopy(source.Span);
        using var codec = SKCodec.Create(data);
        if (codec is null
            || codec.EncodedFormat is not
                (SKEncodedImageFormat.Png
                or SKEncodedImageFormat.Jpeg
                or SKEncodedImageFormat.Webp)
            || codec.Info.Width <= 0
            || codec.Info.Height <= 0
            || codec.Info.Width > maxDecodeEdge
            || codec.Info.Height > maxDecodeEdge
            || (long)codec.Info.Width * codec.Info.Height > MaxPixels
            || codec.FrameCount > 1)
        {
            return AvatarImageResult.Refuse("Choose a PNG, JPEG, or WebP picture that can be read.");
        }

        using var bitmap = SKBitmap.Decode(codec);
        if (bitmap is null)
        {
            return AvatarImageResult.Refuse("The picture could not be read.");
        }

        var square = Math.Min(bitmap.Width, bitmap.Height);
        var edge = Math.Min(square, BotPicture.Edge);
        using var surface = SKSurface.Create(
            new SKImageInfo(edge, edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        if (surface is null)
        {
            return AvatarImageResult.Refuse("The picture could not be made ready.");
        }

        var sourceRect = new SKRect(
            (bitmap.Width - square) / 2,
            (bitmap.Height - square) / 2,
            (bitmap.Width + square) / 2,
            (bitmap.Height + square) / 2);
        surface.Canvas.Clear(SKColors.Transparent);
        surface.Canvas.DrawBitmap(bitmap, sourceRect, new SKRect(0, 0, edge, edge), sampling);
        surface.Canvas.Flush();
        using var image = surface.Snapshot();
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        var bytes = encoded?.ToArray();
        if (bytes is null)
        {
            return AvatarImageResult.Refuse("The picture could not be made ready.");
        }

        return bytes.Length > maxBytes
            ? AvatarImageResult.Refuse(FileWords.TooLarge(bytes.Length, maxBytes))
            : AvatarImageResult.Keep(bytes, edge);
    }

    #endregion
}

internal sealed record AvatarImageResult(byte[]? Bytes, int Edge = 0, string? Refusal = null)
{
    #region Public Methods

    public static AvatarImageResult Keep(byte[] bytes, int edge) => new(bytes, edge);

    public static AvatarImageResult Refuse(string sentence) => new(null, Refusal: sentence);

    #endregion
}
