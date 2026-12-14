namespace Drover.Engine.Files;

/// <summary>
/// A picture made the size a model reads. Providers scale a large picture down before the model sees it (Anthropic to
/// about 1568 pixels on the long edge, OpenAI to 2048 and then 768 on the short edge) and refuse one over a byte limit
/// (Anthropic, 5 MB once encoded), so a phone photo sent as taken costs megabytes on every call and can fail the call.
/// A picture larger than <see cref="MaxEdge"/> on its long edge or than <see cref="MaxBytes"/> is drawn again at most
/// <see cref="MaxEdge"/> on its long edge, turned upright as its camera recorded, as a JPEG, or as a PNG when it has
/// see-through parts. A picture that is small enough, animated, or cannot be read is given as it is.
/// </summary>
internal static class ModelPicture
{
    #region Private Fields

    /// <summary>The longest edge a picture is given at: the size Anthropic scales larger ones down to.</summary>
    public const int MaxEdge = 1568;

    /// <summary>The most bytes a picture is given as: under 5 MB once written as base64.</summary>
    public const int MaxBytes = 3_750_000;

    private const long MaxPixels = 100_000_000;

    private const int JpegQuality = 85;

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Public Methods

    /// <summary>The picture at a size a model reads, or <paramref name="image"/> when it already is one or cannot be read.</summary>
    public static ToolImage Fit(ToolImage image)
    {
        using var data = SKData.CreateCopy(image.Data.Span);
        using var codec = SKCodec.Create(data);

        if (codec is null || codec.FrameCount > 1)
        {
            return image;
        }

        var width = codec.Info.Width;
        var height = codec.Info.Height;

        if (width <= 0 || height <= 0 || (long)width * height > MaxPixels)
        {
            return image;
        }

        if (Math.Max(width, height) <= MaxEdge && image.Data.Length <= MaxBytes)
        {
            return image;
        }

        var scale = Math.Min(1d, (double)MaxEdge / Math.Max(width, height));
        var targetWidth = Math.Max(1, (int)Math.Round(width * scale));
        var targetHeight = Math.Max(1, (int)Math.Round(height * scale));
        using var decoded = Decode(codec, targetWidth, targetHeight);

        if (decoded is null)
        {
            return image;
        }

        var seeThrough = codec.Info.AlphaType is not SKAlphaType.Opaque
            && codec.EncodedFormat is SKEncodedImageFormat.Png or SKEncodedImageFormat.Webp or SKEncodedImageFormat.Gif;

        if (seeThrough && Draw(decoded, codec.EncodedOrigin, targetWidth, targetHeight, SKColors.Transparent, SKEncodedImageFormat.Png) is { Length: <= MaxBytes } png)
        {
            return new ToolImage(png, "image/png");
        }

        return Draw(decoded, codec.EncodedOrigin, targetWidth, targetHeight, SKColors.White, SKEncodedImageFormat.Jpeg) is { Length: <= MaxBytes } jpeg
            ? new ToolImage(jpeg, "image/jpeg")
            : image;
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The picture decoded at the smallest size the codec offers that is still at least the target, so a large JPEG is
    /// never decoded at full size.
    /// </summary>
    private static SKBitmap? Decode(SKCodec codec, int targetWidth, int targetHeight)
    {
        var size = codec.GetScaledDimensions((float)targetWidth / codec.Info.Width);

        if (size.Width < targetWidth || size.Height < targetHeight)
        {
            size = new SKSizeI(codec.Info.Width, codec.Info.Height);
        }

        var info = new SKImageInfo(size.Width, size.Height, SKColorType.Bgra8888, SKAlphaType.Premul);
        var bitmap = new SKBitmap(info);
        var result = codec.GetPixels(info, bitmap.GetPixels());

        if (result is SKCodecResult.Success or SKCodecResult.IncompleteInput)
        {
            return bitmap;
        }

        bitmap.Dispose();
        return null;
    }

    /// <summary>The picture drawn upright at the target size and encoded, or null when it could not be.</summary>
    private static byte[]? Draw(SKBitmap decoded, SKEncodedOrigin origin, int width, int height, SKColor background, SKEncodedImageFormat format)
    {
        var turned = origin is SKEncodedOrigin.LeftTop or SKEncodedOrigin.RightTop or SKEncodedOrigin.RightBottom or SKEncodedOrigin.LeftBottom;
        var uprightWidth = turned ? height : width;
        var uprightHeight = turned ? width : height;
        using var surface = SKSurface.Create(new SKImageInfo(uprightWidth, uprightHeight, SKColorType.Bgra8888, SKAlphaType.Premul));

        if (surface is null)
        {
            return null;
        }

        surface.Canvas.Clear(background);
        surface.Canvas.SetMatrix(Upright(origin, uprightWidth, uprightHeight));
        surface.Canvas.DrawBitmap(decoded, new SKRect(0, 0, decoded.Width, decoded.Height), new SKRect(0, 0, width, height), sampling);
        surface.Canvas.Flush();
        using var snapshot = surface.Snapshot();
        using var encoded = snapshot.Encode(format, JpegQuality);
        return encoded?.ToArray();
    }

    /// <summary>What turns a picture stored as <paramref name="origin"/> says into one drawn upright.</summary>
    private static SKMatrix Upright(SKEncodedOrigin origin, int width, int height) => origin switch
    {
        SKEncodedOrigin.TopRight => new SKMatrix(-1, 0, width, 0, 1, 0, 0, 0, 1),
        SKEncodedOrigin.BottomRight => new SKMatrix(-1, 0, width, 0, -1, height, 0, 0, 1),
        SKEncodedOrigin.BottomLeft => new SKMatrix(1, 0, 0, 0, -1, height, 0, 0, 1),
        SKEncodedOrigin.LeftTop => new SKMatrix(0, 1, 0, 1, 0, 0, 0, 0, 1),
        SKEncodedOrigin.RightTop => new SKMatrix(0, -1, width, 1, 0, 0, 0, 0, 1),
        SKEncodedOrigin.RightBottom => new SKMatrix(0, -1, width, -1, 0, height, 0, 0, 1),
        SKEncodedOrigin.LeftBottom => new SKMatrix(0, 1, 0, -1, 0, height, 0, 0, 1),
        _ => SKMatrix.Identity,
    };

    #endregion
}
