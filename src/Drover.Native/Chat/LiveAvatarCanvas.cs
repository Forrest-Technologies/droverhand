namespace Drover.Native.Chat;

/// <summary>
/// Renders live avatar JPEG frames directly onto Skia without allocating a <c>WriteableBitmap</c> or copying pixels
/// through <c>PixelBuffer</c>. On multi-threaded heads, JPEG decoding runs on a single-slot background worker into
/// ping-pong <see cref="SKBitmap"/> buffers so the UI thread never blocks on decoding and stale frames are skipped.
/// On WebAssembly, decoding reuses a single bitmap and asks libjpeg-turbo for scaled DCT decoding when oversized.
/// </summary>
internal sealed class LiveAvatarCanvas : SKCanvasElement
{
    #region Private Fields

    private const long MaxPixels = 1280 * 720;

    private static readonly SKSamplingOptions sampling = new(SKFilterMode.Linear, SKMipmapMode.None);

    private readonly Lock gate = new();

    private SKBitmap? frontBitmap;

    private SKBitmap? backBitmap;

    private byte[]? pendingJpeg;

    private bool decoding;

    private int uiNotifyQueued;

    private int generation;

    private int targetRenderWidth;

    private int targetRenderHeight;

    #endregion

    #region Constructors

    public LiveAvatarCanvas()
    {
        IsHitTestVisible = false;
        HorizontalAlignment = HorizontalAlignment.Center;
        SizeChanged += (_, _) => UpdateTargetRenderSize();
        Unloaded += (_, _) => Clear();
    }

    #endregion

    #region Properties

    public int PixelWidth { get; private set; }

    public int PixelHeight { get; private set; }

    public bool HasFrame => PixelWidth > 0 && PixelHeight > 0;

    public event Action? FrameReady;

    #endregion

    #region Public Methods

    public void ShowFrame(byte[] jpeg)
    {
        UpdateTargetRenderSize();
        if (OperatingSystem.IsBrowser())
        {
            ShowSynchronously(jpeg);
            return;
        }

        var startWorker = false;
        int activeGeneration;
        lock (gate)
        {
            pendingJpeg = jpeg;
            activeGeneration = generation;
            if (!decoding)
            {
                decoding = true;
                startWorker = true;
            }
        }

        if (startWorker)
        {
            _ = Task.Run(() => DecodeLoop(activeGeneration));
        }
    }

    public void Clear()
    {
        lock (gate)
        {
            generation++;
            pendingJpeg = null;
            frontBitmap?.Dispose();
            frontBitmap = null;
            if (!decoding)
            {
                backBitmap?.Dispose();
                backBitmap = null;
            }
        }

        Volatile.Write(ref uiNotifyQueued, 0);
        PixelWidth = 0;
        PixelHeight = 0;
        Invalidate();
    }

    #endregion

    #region Overrides

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Image);

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        if (area.Width <= 0 || area.Height <= 0)
        {
            return;
        }

        lock (gate)
        {
            if (frontBitmap is not { } bitmap || bitmap.Width <= 0 || bitmap.Height <= 0)
            {
                return;
            }

            var destination = UniformRect((float)area.Width, (float)area.Height, bitmap.Width, bitmap.Height);
            using var image = SKImage.FromPixels(bitmap.Info, bitmap.GetPixels(), bitmap.RowBytes);
            if (image is not null)
            {
                canvas.DrawImage(image, destination, sampling);
            }
        }
    }

    #endregion

    #region Private Methods

    private void UpdateTargetRenderSize()
    {
        var scale = XamlRoot?.RasterizationScale is > 0 and var dpi ? dpi : 1.0;
        Volatile.Write(ref targetRenderWidth, (int)Math.Ceiling(ActualWidth * scale));
        Volatile.Write(ref targetRenderHeight, (int)Math.Ceiling(ActualHeight * scale));
    }

    private void ShowSynchronously(byte[] jpeg)
    {
        var decoded = DecodeInto(jpeg, ref frontBitmap, Volatile.Read(ref targetRenderWidth), Volatile.Read(ref targetRenderHeight));
        if (decoded is not var (sourceWidth, sourceHeight))
        {
            return;
        }

        var changed = PixelWidth != sourceWidth || PixelHeight != sourceHeight;
        (PixelWidth, PixelHeight) = (sourceWidth, sourceHeight);
        if (changed)
        {
            FrameReady?.Invoke();
        }

        Invalidate();
    }

    private void DecodeLoop(int startedGeneration)
    {
        while (true)
        {
            byte[]? next;
            lock (gate)
            {
                if (generation != startedGeneration || pendingJpeg is null)
                {
                    decoding = false;
                    if (generation != startedGeneration)
                    {
                        backBitmap?.Dispose();
                        backBitmap = null;
                    }

                    return;
                }

                next = pendingJpeg;
                pendingJpeg = null;
            }

            var decoded = DecodeInto(
                next, ref backBitmap, Volatile.Read(ref targetRenderWidth), Volatile.Read(ref targetRenderHeight));
            if (decoded is not var (sourceWidth, sourceHeight))
            {
                continue;
            }

            var published = false;
            lock (gate)
            {
                if (generation == startedGeneration)
                {
                    (frontBitmap, backBitmap) = (backBitmap, frontBitmap);
                    published = true;
                }
            }

            if (published && Interlocked.Exchange(ref uiNotifyQueued, 1) == 0)
            {
                DispatcherQueue.TryEnqueue(() => ApplyDecodedFrame(startedGeneration, sourceWidth, sourceHeight));
            }
        }
    }

    private void ApplyDecodedFrame(int expectedGeneration, int sourceWidth, int sourceHeight)
    {
        Volatile.Write(ref uiNotifyQueued, 0);
        int currentGeneration;
        lock (gate)
        {
            currentGeneration = generation;
        }

        if (currentGeneration != expectedGeneration)
        {
            return;
        }

        var changed = PixelWidth != sourceWidth || PixelHeight != sourceHeight;
        (PixelWidth, PixelHeight) = (sourceWidth, sourceHeight);
        if (changed)
        {
            FrameReady?.Invoke();
        }

        Invalidate();
    }

    private static (int SourceWidth, int SourceHeight)? DecodeInto(
        byte[] bytes, ref SKBitmap? target, int renderWidth, int renderHeight)
    {
        var handle = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try
        {
            using var data = SKData.Create(handle.AddrOfPinnedObject(), bytes.Length);
            using var codec = SKCodec.Create(data);
            if (codec is null
                || codec.EncodedFormat is not (SKEncodedImageFormat.Jpeg or SKEncodedImageFormat.Png or SKEncodedImageFormat.Webp)
                || codec.FrameCount > 1
                || (long)codec.Info.Width * codec.Info.Height > MaxPixels)
            {
                return null;
            }

            var sourceWidth = codec.Info.Width;
            var sourceHeight = codec.Info.Height;
            var decodeWidth = sourceWidth;
            var decodeHeight = sourceHeight;

            if (renderWidth > 0 && renderHeight > 0 && codec.EncodedFormat is SKEncodedImageFormat.Jpeg)
            {
                var scale = Math.Max((float)renderWidth / sourceWidth, (float)renderHeight / sourceHeight);
                if (scale < 0.75f)
                {
                    var scaled = codec.GetScaledDimensions(scale);
                    if (scaled.Width >= renderWidth && scaled.Height >= renderHeight)
                    {
                        decodeWidth = scaled.Width;
                        decodeHeight = scaled.Height;
                    }
                }
            }

            var info = new SKImageInfo(decodeWidth, decodeHeight, SKColorType.Bgra8888, SKAlphaType.Opaque);
            if (target is null || target.Width != decodeWidth || target.Height != decodeHeight)
            {
                target?.Dispose();
                target = new(info);
            }

            if (target.GetPixels() == IntPtr.Zero || codec.GetPixels(info, target.GetPixels()) is not SKCodecResult.Success)
            {
                return null;
            }

            return (sourceWidth, sourceHeight);
        }
        finally
        {
            handle.Free();
        }
    }

    private static SKRect UniformRect(float areaWidth, float areaHeight, int bitmapWidth, int bitmapHeight)
    {
        var scale = Math.Min(areaWidth / bitmapWidth, areaHeight / bitmapHeight);
        var width = bitmapWidth * scale;
        var height = bitmapHeight * scale;
        var left = (areaWidth - width) / 2f;
        var top = (areaHeight - height) / 2f;
        return SKRect.Create(left, top, width, height);
    }

    #endregion
}
