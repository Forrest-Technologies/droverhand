namespace Drover.Native.Platform;

/// <summary>
/// A picture from the screen driver made one that can be sent: a PNG, or a JPEG where a look asks for one, whose
/// longest side is within the side asked for. The driver is asked for that side already; this is for a picture that
/// came larger, in another format, or is wanted as a JPEG, and it uses the drawing library the app already has
/// (docs/architecture/22-your-own-computer.md, "Images").
/// </summary>
internal static class ScreenPictures
{
    #region Public Methods

    /// <summary>The picture as a PNG no longer than <paramref name="longestSide"/>, or null for bytes that are no picture.</summary>
    public static ScreenCapture? AsPng(byte[] picture, int longestSide) =>
        Encoded(picture, longestSide, SKEncodedImageFormat.Png, 100, PictureFormat.Png);

    /// <summary>
    /// The picture as a JPEG at <paramref name="quality"/> no longer than <paramref name="longestSide"/>, the same
    /// size <see cref="AsPng"/> makes it, or null for bytes that are no picture or a JPEG that cannot be written.
    /// </summary>
    public static ScreenCapture? AsJpeg(byte[] picture, int longestSide, int quality) =>
        Encoded(picture, longestSide, SKEncodedImageFormat.Jpeg, Math.Clamp(quality, 1, 100), PictureFormat.Jpeg);

    #endregion

    #region Private Methods

    private static ScreenCapture? Encoded(
        byte[] picture,
        int longestSide,
        SKEncodedImageFormat format,
        int quality,
        string mediaType)
    {
        using var decoded = SKBitmap.Decode(picture);

        if (decoded is null || decoded.Width < 1 || decoded.Height < 1)
        {
            return null;
        }

        var scale = Math.Min(1d, (double)longestSide / Math.Max(decoded.Width, decoded.Height));
        var width = Math.Max(1, (int)Math.Round(decoded.Width * scale));
        var height = Math.Max(1, (int)Math.Round(decoded.Height * scale));

        using var sized = scale < 1
            ? decoded.Resize(new SKImageInfo(width, height), new SKSamplingOptions(SKCubicResampler.Mitchell))
            : decoded.Copy();
        using var encoded = sized?.Encode(format, quality);
        return encoded is null ? null : new ScreenCapture(encoded.ToArray(), width, height, null) { MediaType = mediaType };
    }

    #endregion
}
