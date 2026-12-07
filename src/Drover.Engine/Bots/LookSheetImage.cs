namespace Drover.Engine.Bots;

/// <summary>A bot's animation sheet checked and written again as one PNG at its own size.</summary>
internal static class SheetImage
{
    #region Private Fields

    private const int MaxDimension = 32_768;

    private const long MaxPixels = 32_000_000;

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Public Methods

    public static SheetImageResult Clean(ReadOnlyMemory<byte> source, int maxBytes)
    {
        if (source.Length > maxBytes)
        {
            return SheetImageResult.Refuse(FileWords.TooLarge(source.Length, maxBytes));
        }

        using var data = SKData.CreateCopy(source.Span);
        using var codec = SKCodec.Create(data);
        if (codec is null
            || codec.EncodedFormat is not
                (SKEncodedImageFormat.Png
                or SKEncodedImageFormat.Jpeg
                or SKEncodedImageFormat.Webp)
            || codec.FrameCount > 1
            || codec.Info.Width <= 0
            || codec.Info.Height <= 0
            || codec.Info.Width > MaxDimension
            || codec.Info.Height > MaxDimension
            || (long)codec.Info.Width * codec.Info.Height > MaxPixels)
        {
            return SheetImageResult.Refuse("Choose a PNG, JPEG, or WebP picture that can be read.");
        }

        using var bitmap = SKBitmap.Decode(codec);
        if (bitmap is null)
        {
            return SheetImageResult.Refuse("The picture could not be read.");
        }

        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        var bytes = encoded?.ToArray();
        if (bytes is null)
        {
            return SheetImageResult.Refuse("The picture could not be made ready.");
        }

        return bytes.Length > maxBytes
            ? SheetImageResult.Refuse(FileWords.TooLarge(bytes.Length, maxBytes))
            : SheetImageResult.Keep(bytes, bitmap.Width, bitmap.Height);
    }

    #endregion
}

/// <summary>A sheet picture and its size, or the sentence saying why it cannot be kept.</summary>
internal sealed record SheetImageResult(byte[]? Bytes, int Width = 0, int Height = 0, string? Refusal = null)
{
    #region Public Methods

    public static SheetImageResult Keep(byte[] bytes, int width, int height) => new(bytes, width, height);

    public static SheetImageResult Refuse(string sentence) => new(null, Refusal: sentence);

    #endregion
}
