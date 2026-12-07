namespace Drover.Native.Controls;

/// <summary>
/// Reads a bot's picture or animation sheet for <see cref="Avatar"/>. The server checks who asks for a file, and on a
/// device the app reaches the server only through its own client, so the picture is read through that client and
/// decoded here; an image control given the address would ask a host that does not exist. Each picture is read once
/// and shared by every head that shows it.
/// </summary>
internal static class AvatarPictures
{
    #region Private Fields

    private static readonly PictureShelf<AvatarPicture> shelf = new(MaxPictures, MaxHeldPixels);

    // One entry for each picture being read now, removed when its read ends.
    private static readonly Dictionary<string, Task<AvatarPicture?>> reading = [];

    // When each picture that could not be read was last tried, so a list of heads does not ask for a missing
    // picture once for every row. Emptied when it reaches MaxPictures.
    private static readonly Dictionary<string, long> refused = [];

    private static readonly SemaphoreSlim slots = new(ReadsAtOnce);

    // How long a read may go without a byte arriving. A slow line that keeps sending is waited for.
    private static readonly TimeSpan patience = TimeSpan.FromSeconds(20);

    #endregion

    #region Constants

    private const int MaxPictures = 64;

    // About 190 MB of decoded pictures at the very most; a bot's sheet is a few million pixels.
    private const long MaxHeldPixels = 48_000_000;

    private const long MaxPicturePixels = 24_000_000;

    private const int MaxPictureBytes = 32 * 1024 * 1024;

    private const int ReadsAtOnce = 4;

    private const long TryAgainAfterMilliseconds = 30_000;

    #endregion

    #region Public Methods

    /// <summary>The picture, when it has been read already.</summary>
    public static AvatarPicture? Find(string address) => shelf.Find(address);

    /// <summary>
    /// Reads the picture, or joins the read already under way. Null when it cannot be read or shown. A sheet is kept
    /// as pixels the avatar draws itself; a picture is kept for an image control.
    /// </summary>
    public static Task<AvatarPicture?> Read(string address, bool sheet = false)
    {
        if (shelf.Find(address) is { } kept)
        {
            return Task.FromResult<AvatarPicture?>(kept);
        }

        if (refused.TryGetValue(address, out var at) && Environment.TickCount64 - at < TryAgainAfterMilliseconds)
        {
            return Task.FromResult<AvatarPicture?>(null);
        }

        if (!reading.TryGetValue(address, out var read))
        {
            read = ReadOnce(address, sheet);
            if (!read.IsCompleted)
            {
                reading[address] = read;
            }
        }

        return read;
    }

    internal static SKBitmap? Decode(byte[] bytes, long maxPixels = MaxPicturePixels)
    {
        using var data = SKData.CreateCopy(bytes);
        using var codec = SKCodec.Create(data);
        if (codec is null
            || codec.EncodedFormat is not (SKEncodedImageFormat.Png or SKEncodedImageFormat.Jpeg or SKEncodedImageFormat.Webp)
            || codec.FrameCount > 1
            || (long)codec.Info.Width * codec.Info.Height > maxPixels)
        {
            return null;
        }

        var pixels = new SKBitmap(new SKImageInfo(codec.Info.Width, codec.Info.Height, SKColorType.Bgra8888, SKAlphaType.Premul));
        if (pixels.GetPixels() == IntPtr.Zero || codec.GetPixels(pixels.Info, pixels.GetPixels()) is not SKCodecResult.Success)
        {
            pixels.Dispose();
            return null;
        }

        return pixels;
    }

    #endregion

    #region Private Methods

    private static async Task<AvatarPicture?> ReadOnce(string address, bool sheet)
    {
        var read = await ReadAndDecode(address, sheet);
        reading.Remove(address);
        if (read is null)
        {
            if (refused.Count >= MaxPictures)
            {
                refused.Clear();
            }

            refused[address] = Environment.TickCount64;
        }
        else
        {
            refused.Remove(address);
        }

        return read;
    }

    private static async Task<AvatarPicture?> ReadAndDecode(string address, bool sheet)
    {
        try
        {
            await slots.WaitAsync();
            try
            {
                using var timeout = new CancellationTokenSource(patience);
                var bytes = await ReadBytes(address, timeout);
                using var pixels = bytes is null ? null : await Task.Run(() => Decode(bytes));
                if (pixels is null)
                {
                    return null;
                }

                var cutOut = pixels.GetPixel(0, 0).Alpha == 0;
                var picture = sheet
                    ? new AvatarPicture(null, SKImage.FromBitmap(pixels), cutOut)
                    : new AvatarPicture(Shown(pixels), null, cutOut);
                shelf.Keep(address, picture, (long)pixels.Width * pixels.Height);
                return picture;
            }
            finally
            {
                slots.Release();
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception)
            || exception is OperationCanceledException or ArgumentException or IOException or InvalidOperationException)
        {
            Log.For<Avatar>().LogWarning(exception, "A bot's picture could not be read");
            return null;
        }
    }

    private static async Task<byte[]?> ReadBytes(string address, CancellationTokenSource timeout)
    {
        var cancellationToken = timeout.Token;
        var api = ((App)Application.Current).Services.GetRequiredService<DroverApi>();
        using var response = await api.OpenConversationFile(address, cancellationToken);
        if (response.Content.Headers.ContentLength > MaxPictureBytes)
        {
            return null;
        }

        await using var content = await response.Content.ReadAsStreamAsync(cancellationToken);
        using var held = new MemoryStream();
        var buffer = ArrayPool<byte>.Shared.Rent(81920);
        try
        {
            int read;
            while ((read = await content.ReadAsync(buffer, cancellationToken)) > 0)
            {
                if (held.Length + read > MaxPictureBytes)
                {
                    return null;
                }

                await held.WriteAsync(buffer.AsMemory(0, read), cancellationToken);
                timeout.CancelAfter(patience);
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }

        return held.ToArray();
    }

    private static Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap Shown(SKBitmap pixels)
    {
        var bitmap = new Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap(pixels.Width, pixels.Height);
        using (var stream = bitmap.PixelBuffer.AsStream())
        {
            stream.Write(pixels.GetPixelSpan());
        }

        bitmap.Invalidate();
        return bitmap;
    }

    #endregion
}

/// <summary>
/// A decoded picture and whether its background is clear. A cut-out is drawn as it is, with nothing behind it; a
/// picture with a background is drawn as a disc. A still picture has a <see cref="Source"/> for an image control. A
/// sheet has <see cref="Pixels"/>, which the avatar draws itself and every head showing the sheet shares, so they
/// are never disposed here.
/// </summary>
internal sealed record AvatarPicture(Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? Source, SKImage? Pixels, bool CutOut);
