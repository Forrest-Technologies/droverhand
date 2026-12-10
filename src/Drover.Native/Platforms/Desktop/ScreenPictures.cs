namespace Drover.Native.Platform;

/// <summary>
/// A picture from the screen driver made one that can be sent: a PNG whose longest side is within the limit. The
/// driver is asked for that already; this is for a picture that came larger or in another format, and it uses the
/// drawing library the app already has (docs/architecture/22-your-own-computer.md, "Images").
/// </summary>
internal static class ScreenPictures
{
    #region Public Methods

    /// <summary>The picture as a PNG no longer than <paramref name="longestSide"/>, or null for bytes that are no picture.</summary>
    public static ScreenCapture? AsPng(byte[] picture, int longestSide)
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
        using var encoded = sized?.Encode(SKEncodedImageFormat.Png, 100);
        return encoded is null ? null : new ScreenCapture(encoded.ToArray(), width, height, null);
    }

    #endregion
}
