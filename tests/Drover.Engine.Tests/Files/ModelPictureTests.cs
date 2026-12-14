namespace Drover.Engine.Tests.Files;

/// <summary>
/// A picture given to a model is made the size a model reads: a phone photo shrinks to a JPEG of at most
/// <see cref="ModelPicture.MaxEdge"/> on its long edge, turned upright, and a small picture is given as it is.
/// </summary>
public sealed class ModelPictureTests
{
    #region Tests

    [Fact]
    public void A_large_photo_shrinks_to_a_jpeg_a_model_reads()
    {
        var photo = Encode(Noise(4000, 3000), SKEncodedImageFormat.Jpeg, 95);
        photo.Length.Should().BeGreaterThan(ModelPicture.MaxBytes, "the test photo must be one a provider refuses");

        var fitted = ModelPicture.Fit(new ToolImage(photo, "image/jpeg"));

        fitted.MediaType.Should().Be("image/jpeg");
        fitted.Data.Length.Should().BeLessThanOrEqualTo(ModelPicture.MaxBytes);
        Size(fitted).Should().Be((1568, 1176));
    }

    [Fact]
    public void A_photo_the_camera_held_on_its_side_is_turned_upright()
    {
        var photo = WithOrientation(Encode(Noise(2000, 1000), SKEncodedImageFormat.Jpeg, 90), 6);

        var fitted = ModelPicture.Fit(new ToolImage(photo, "image/jpeg"));

        Size(fitted).Should().Be((784, 1568));
    }

    [Fact]
    public void A_large_picture_with_see_through_parts_stays_a_png()
    {
        var picture = Encode(Badge(2400, 1200), SKEncodedImageFormat.Png, 100);

        var fitted = ModelPicture.Fit(new ToolImage(picture, "image/png"));

        fitted.MediaType.Should().Be("image/png");
        Size(fitted).Should().Be((1568, 784));
    }

    [Fact]
    public void A_small_picture_and_one_that_cannot_be_read_are_given_as_they_are()
    {
        var small = new ToolImage(Encode(Noise(800, 600), SKEncodedImageFormat.Jpeg, 90), "image/jpeg");
        var unreadable = new ToolImage(new byte[] { 1, 2, 3 }, "image/heic");

        ModelPicture.Fit(small).Should().BeSameAs(small);
        ModelPicture.Fit(unreadable).Should().BeSameAs(unreadable);
    }

    #endregion

    #region Private Methods

    private static SKBitmap Noise(int width, int height)
    {
        var bitmap = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));
        var random = new Random(7);
        var pixels = new SKColor[width * height];
        var channels = new byte[3];

        for (var index = 0; index < pixels.Length; index++)
        {
            random.NextBytes(channels);
            pixels[index] = new SKColor(channels[0], channels[1], channels[2]);
        }

        bitmap.Pixels = pixels;
        return bitmap;
    }

    /// <summary>A plain shape on a clear background, as a logo or a screenshot of one is.</summary>
    private static SKBitmap Badge(int width, int height)
    {
        var bitmap = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));

        using (var canvas = new SKCanvas(bitmap))
        using (var paint = new SKPaint { Color = SKColors.SeaGreen, IsAntialias = true })
        {
            canvas.Clear(SKColors.Transparent);
            canvas.DrawCircle(width / 2f, height / 2f, height / 3f, paint);
        }

        return bitmap;
    }

    private static byte[] Encode(SKBitmap bitmap, SKEncodedImageFormat format, int quality)
    {
        using (bitmap)
        using (var image = SKImage.FromBitmap(bitmap))
        using (var encoded = image.Encode(format, quality))
        {
            return encoded.ToArray();
        }
    }

    /// <summary>The JPEG with an Exif segment that records <paramref name="orientation"/>, as a phone camera writes it.</summary>
    private static byte[] WithOrientation(byte[] jpeg, ushort orientation)
    {
        byte[] tiff =
        [
            (byte)'M', (byte)'M', 0, 42, 0, 0, 0, 8,
            0, 1,
            0x01, 0x12, 0, 3, 0, 0, 0, 1, (byte)(orientation >> 8), (byte)orientation, 0, 0,
            0, 0, 0, 0,
        ];
        byte[] exif = [.. "Exif"u8, 0, 0, .. tiff];
        var length = exif.Length + 2;
        byte[] segment = [0xFF, 0xE1, (byte)(length >> 8), (byte)length, .. exif];
        return [.. jpeg.AsSpan(0, 2), .. segment, .. jpeg.AsSpan(2)];
    }

    private static (int Width, int Height) Size(ToolImage image)
    {
        using var bitmap = SKBitmap.Decode(image.Data.ToArray());
        return (bitmap.Width, bitmap.Height);
    }

    #endregion
}
