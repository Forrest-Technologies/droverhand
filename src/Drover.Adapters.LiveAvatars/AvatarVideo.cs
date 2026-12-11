namespace Drover.Adapters.LiveAvatars;

/// <summary>
/// Decodes the provider's H.264 and sends JPEG frames every client can display. H.264 decoding runs independently of
/// color conversion, resizing, and JPEG encoding so WebRTC packets never stall behind image work, and stale frames are
/// skipped before encoding. Buffers are reused across frames.
/// </summary>
internal sealed class AvatarVideo(AvatarVideoLimits? selectedLimits = null, Func<bool?>? speaking = null) : IDisposable
{
    #region Private Fields

    private readonly H264Decoder decoder = new([]) { ConcealErrors = true };

    private readonly AvatarVideoLimits limits = selectedLimits ?? AvatarVideoLimits.Default;

    private SKBitmap? fullBitmap;

    private SKBitmap? scaledBitmap;

    private uint? lastFrame;

    #endregion

    #region Constants

    private const int Quality = 78;

    private const int RtpTicksPerSecond = 90_000;

    private const long KeyFrameRetryMs = 350;

    private static readonly SKSamplingOptions sampling = new(SKFilterMode.Linear, SKMipmapMode.None);

    private static readonly SKJpegEncoderOptions jpegOptions = new(
        Quality, SKJpegEncoderDownsample.Downsample420, SKJpegEncoderAlphaOption.Ignore);

    private static readonly Vector128<byte> chromaDupMask =
        Vector128.Create((byte)0, 0, 1, 1, 2, 2, 3, 3, 255, 255, 255, 255, 255, 255, 255, 255);

    private static readonly Vector128<byte> interleavePairMask =
        Vector128.Create((byte)0, 8, 1, 9, 2, 10, 3, 11, 4, 12, 5, 13, 6, 14, 7, 15);

    private static readonly Vector128<byte> bgLowMask =
        Vector128.Create((byte)0, 1, 255, 255, 2, 3, 255, 255, 4, 5, 255, 255, 6, 7, 255, 255);

    private static readonly Vector128<byte> raLowMask =
        Vector128.Create((byte)255, 255, 0, 1, 255, 255, 2, 3, 255, 255, 4, 5, 255, 255, 6, 7);

    private static readonly Vector128<byte> bgHighMask =
        Vector128.Create((byte)8, 9, 255, 255, 10, 11, 255, 255, 12, 13, 255, 255, 14, 15, 255, 255);

    private static readonly Vector128<byte> raHighMask =
        Vector128.Create((byte)255, 255, 8, 9, 255, 255, 10, 11, 255, 255, 12, 13, 255, 255, 14, 15);

    #endregion

    #region Public Methods

    public async IAsyncEnumerable<LiveAvatarFrame> Read(
        PeerConnection peer, ILogger logger, [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        using var latest = new LatestYuvSlot();
        using var reading = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var decoding = DecodeStream(peer, latest, logger, reading.Token);

        try
        {
            var rented = new YuvFrameBuffer();
            while (await latest.TryTake(rented, cancellationToken) is { } next)
            {
                rented = next;
                yield return new(Encode(rented), rented.Timestamp, rented.Speaking);
            }
        }
        finally
        {
            await reading.CancelAsync();
            try
            {
                await decoding;
            }
            catch (OperationCanceledException) when (reading.IsCancellationRequested)
            {
                logger.LogDebug("Live avatar video reading stopped");
            }
        }
    }

    internal byte[]? Decode(EncodedVideoFrame packet, out bool damaged, bool show = true)
    {
        return DecodeFrame(packet, out damaged, show)?.Jpeg;
    }

    internal LiveAvatarFrame? DecodeFrame(EncodedVideoFrame packet, out bool damaged, bool show = true)
    {
        if (packet.Codec is not VideoCodec.H264)
        {
            throw new NotSupportedException("The avatar video must be H.264.");
        }

        damaged = false;
        LiveAvatarFrame? latest = null;
        var minFrameTicks = (uint)(RtpTicksPerSecond / limits.FramesPerSecond);
        foreach (var frame in decoder.Decode(packet.Payload, packet.Timestamp))
        {
            using (frame)
            {
                if (frame.IsDamaged)
                {
                    damaged = true;
                    continue;
                }

                var timestamp = (uint)frame.Pts;
                if (show && (lastFrame is not { } last || unchecked(timestamp - last) >= minFrameTicks))
                {
                    latest = new(Encode(frame), timestamp);
                    lastFrame = timestamp;
                }
            }
        }

        return latest;
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        fullBitmap?.Dispose();
        fullBitmap = null;
        scaledBitmap?.Dispose();
        scaledBitmap = null;
    }

    #endregion

    #region Private Methods

    private async Task DecodeStream(
        PeerConnection peer, LatestYuvSlot latest, ILogger logger, CancellationToken cancellationToken)
    {
        var waitingForKeyFrame = true;
        var canRequestKeyFrame = true;
        var loggedDecodeFailure = false;
        long? lastRequest = null;
        var staging = new YuvFrameBuffer();
        var minFrameTicks = (uint)(RtpTicksPerSecond / limits.FramesPerSecond);

        try
        {
            await foreach (var packet in peer.ReceiveVideoAsync(cancellationToken))
            {
                var published = false;
                try
                {
                    if (packet.Codec is not VideoCodec.H264)
                    {
                        throw new NotSupportedException("The avatar video must be H.264.");
                    }

                    // Decode even before an IDR so the decoder can retain separately transmitted parameter sets.
                    var show = !waitingForKeyFrame || packet.IsKeyFrame;
                    var damaged = false;
                    var captured = false;

                    foreach (var frame in decoder.Decode(packet.Payload, packet.Timestamp))
                    {
                        using (frame)
                        {
                            if (frame.IsDamaged)
                            {
                                damaged = true;
                                continue;
                            }

                            var timestamp = (uint)frame.Pts;
                            if (show && (lastFrame is not { } last || unchecked(timestamp - last) >= minFrameTicks))
                            {
                                if (frame.Format is not PixelFormat.Yuv420P)
                                {
                                    throw new NotSupportedException("The avatar video must use 8-bit YUV 4:2:0.");
                                }

                                // Read as the packet arrives: encoding takes time, and the face may have stopped by then.
                                staging.CopyFrom(frame, timestamp, speaking?.Invoke());
                                lastFrame = timestamp;
                                captured = true;
                            }
                        }
                    }

                    waitingForKeyFrame = damaged || (waitingForKeyFrame && !packet.IsKeyFrame);
                    if (captured)
                    {
                        staging = latest.Publish(staging);
                        published = true;
                    }
                }
                catch (Exception error) when (error is InvalidDataException or EndOfStreamException)
                {
                    if (!loggedDecodeFailure)
                    {
                        logger.LogDebug("Live avatar could not decode a frame ({Reason})", error.GetType().Name);
                        loggedDecodeFailure = true;
                    }

                    waitingForKeyFrame = true;
                }

                var now = Environment.TickCount64;
                if (waitingForKeyFrame && canRequestKeyFrame
                    && (lastRequest is not { } requested || now - requested >= KeyFrameRetryMs))
                {
                    try
                    {
                        peer.RequestVideoKeyFrame(packet.SynchronizationSource);
                        lastRequest = now;
                    }
                    catch (NotSupportedException)
                    {
                        // Picture-loss feedback is optional in the provider's SDP.
                        canRequestKeyFrame = false;
                        logger.LogDebug("The live avatar stream does not support keyframe requests");
                    }
                }

                if (published)
                {
                    loggedDecodeFailure = false;
                }
            }
        }
        finally
        {
            latest.Complete();
        }
    }

    private byte[] Encode(VideoFrame frame)
    {
        if (frame.Format is not PixelFormat.Yuv420P)
        {
            throw new NotSupportedException("The avatar video must use 8-bit YUV 4:2:0.");
        }

        var full = EnsureFullBitmap(frame.Width, frame.Height);
        Convert(frame, full);
        return EncodeBitmap(full);
    }

    private byte[] Encode(YuvFrameBuffer frame)
    {
        var full = EnsureFullBitmap(frame.Width, frame.Height);
        Convert(frame, full);
        return EncodeBitmap(full);
    }

    private SKBitmap EnsureFullBitmap(int width, int height)
    {
        if (fullBitmap is null || fullBitmap.Width != width || fullBitmap.Height != height)
        {
            fullBitmap?.Dispose();
            fullBitmap = new(width, height, SKColorType.Bgra8888, SKAlphaType.Opaque);
        }

        return fullBitmap;
    }

    private byte[] EncodeBitmap(SKBitmap full)
    {
        var scale = Math.Min(1.0, (double)limits.MaxEdge / Math.Max(full.Width, full.Height));
        if (scale >= 1.0)
        {
            return Jpeg(full);
        }

        var targetWidth = Math.Max(1, (int)Math.Round(full.Width * scale));
        var targetHeight = Math.Max(1, (int)Math.Round(full.Height * scale));
        if (scaledBitmap is null || scaledBitmap.Width != targetWidth || scaledBitmap.Height != targetHeight)
        {
            scaledBitmap?.Dispose();
            scaledBitmap = new(targetWidth, targetHeight, SKColorType.Bgra8888, SKAlphaType.Opaque);
        }

        if (!full.PeekPixels().ScalePixels(scaledBitmap.PeekPixels(), sampling))
        {
            throw new InvalidDataException("The avatar picture could not be resized.");
        }

        return Jpeg(scaledBitmap);
    }

    private static void Convert(VideoFrame frame, SKBitmap bitmap)
    {
        var pixels = bitmap.GetPixelSpan();
        var rowBytes = bitmap.RowBytes;
        var width = frame.Width;
        var height = frame.Height;
        var fullRange = frame.ColorRange is ColorRange.Full;

        for (var y = 0; y < height; y++)
        {
            var luma = frame.GetRow(0, y);
            var cb = frame.GetRow(1, y >> 1);
            var cr = frame.GetRow(2, y >> 1);
            var destination = pixels.Slice(y * rowBytes, width * 4);
            if (fullRange)
            {
                ConvertRowFullRange(luma, cb, cr, destination, width);
            }
            else
            {
                ConvertRowLimitedRange(luma, cb, cr, destination, width);
            }
        }
    }

    private static void Convert(YuvFrameBuffer frame, SKBitmap bitmap)
    {
        var pixels = bitmap.GetPixelSpan();
        var rowBytes = bitmap.RowBytes;
        var width = frame.Width;
        var height = frame.Height;
        var chromaWidth = frame.ChromaWidth;
        var fullRange = frame.FullRange;
        var yPlane = frame.YPlane;
        var uPlane = frame.UPlane;
        var vPlane = frame.VPlane;

        for (var y = 0; y < height; y++)
        {
            var luma = yPlane.AsSpan(y * width, width);
            var chromaOffset = (y >> 1) * chromaWidth;
            var cb = uPlane.AsSpan(chromaOffset, chromaWidth);
            var cr = vPlane.AsSpan(chromaOffset, chromaWidth);
            var destination = pixels.Slice(y * rowBytes, width * 4);
            if (fullRange)
            {
                ConvertRowFullRange(luma, cb, cr, destination, width);
            }
            else
            {
                ConvertRowLimitedRange(luma, cb, cr, destination, width);
            }
        }
    }

    private static void ConvertRowFullRange(
        ReadOnlySpan<byte> luma, ReadOnlySpan<byte> cb, ReadOnlySpan<byte> cr, Span<byte> destination, int width)
    {
        var x = 0;
        if (Vector128.IsHardwareAccelerated && width >= 8)
        {
            var zero = Vector128<short>.Zero;
            var maxByte = Vector128.Create((short)255);
            var bias128 = Vector128.Create((short)128);
            var round = Vector128.Create((short)16);
            var cBlue = Vector128.Create((short)57);
            var cGreenBlue = Vector128.Create((short)11);
            var cGreenRed = Vector128.Create((short)23);
            var cRed = Vector128.Create((short)45);

            ref var yRef = ref MemoryMarshal.GetReference(luma);
            ref var cbRef = ref MemoryMarshal.GetReference(cb);
            ref var crRef = ref MemoryMarshal.GetReference(cr);
            ref var dstRef = ref MemoryMarshal.GetReference(destination);

            var limit = width - 8;
            for (; x <= limit; x += 8)
            {
                var yVals = Vector128.WidenLower(Vector64.LoadUnsafe(ref yRef, (nuint)x).ToVector128Unsafe()).AsInt16();
                var cx = x >> 1;
                var uRaw = Vector64.CreateScalarUnsafe(Unsafe.ReadUnaligned<uint>(ref Unsafe.Add(ref cbRef, cx))).AsByte().ToVector128Unsafe();
                var vRaw = Vector64.CreateScalarUnsafe(Unsafe.ReadUnaligned<uint>(ref Unsafe.Add(ref crRef, cx))).AsByte().ToVector128Unsafe();
                var uVals = Vector128.WidenLower(Vector128.Shuffle(uRaw, chromaDupMask)).AsInt16() - bias128;
                var vVals = Vector128.WidenLower(Vector128.Shuffle(vRaw, chromaDupMask)).AsInt16() - bias128;
                var light = Vector128.ShiftLeft(yVals, 5) + round;

                var b = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light + (uVals * cBlue), 5), zero), maxByte);
                var g = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light - (uVals * cGreenBlue) - (vVals * cGreenRed), 5), zero), maxByte);
                var r = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light + (vVals * cRed), 5), zero), maxByte);

                StoreBgra8(b, g, r, maxByte, ref Unsafe.Add(ref dstRef, x * 4));
            }
        }

        for (; x < width; x++)
        {
            var offset = x * 4;
            var light = luma[x] << 8;
            var blue = cb[x >> 1] - 128;
            var red = cr[x >> 1] - 128;
            destination[offset] = Color(light + (blue * 454));
            destination[offset + 1] = Color(light - (blue * 88) - (red * 183));
            destination[offset + 2] = Color(light + (red * 359));
            destination[offset + 3] = 255;
        }
    }

    private static void ConvertRowLimitedRange(
        ReadOnlySpan<byte> luma, ReadOnlySpan<byte> cb, ReadOnlySpan<byte> cr, Span<byte> destination, int width)
    {
        var x = 0;
        if (Vector128.IsHardwareAccelerated && width >= 8)
        {
            var zero = Vector128<short>.Zero;
            var maxByte = Vector128.Create((short)255);
            var bias16 = Vector128.Create((short)16);
            var bias128 = Vector128.Create((short)128);
            var round = Vector128.Create((short)16);
            var cY = Vector128.Create((short)37);
            var cBlue = Vector128.Create((short)65);
            var cGreenBlue = Vector128.Create((short)13);
            var cGreenRed = Vector128.Create((short)26);
            var cRed = Vector128.Create((short)51);

            ref var yRef = ref MemoryMarshal.GetReference(luma);
            ref var cbRef = ref MemoryMarshal.GetReference(cb);
            ref var crRef = ref MemoryMarshal.GetReference(cr);
            ref var dstRef = ref MemoryMarshal.GetReference(destination);

            var limit = width - 8;
            for (; x <= limit; x += 8)
            {
                var yVals = Vector128.WidenLower(Vector64.LoadUnsafe(ref yRef, (nuint)x).ToVector128Unsafe()).AsInt16();
                var cx = x >> 1;
                var uRaw = Vector64.CreateScalarUnsafe(Unsafe.ReadUnaligned<uint>(ref Unsafe.Add(ref cbRef, cx))).AsByte().ToVector128Unsafe();
                var vRaw = Vector64.CreateScalarUnsafe(Unsafe.ReadUnaligned<uint>(ref Unsafe.Add(ref crRef, cx))).AsByte().ToVector128Unsafe();
                var uVals = Vector128.WidenLower(Vector128.Shuffle(uRaw, chromaDupMask)).AsInt16() - bias128;
                var vVals = Vector128.WidenLower(Vector128.Shuffle(vRaw, chromaDupMask)).AsInt16() - bias128;
                var light = ((yVals - bias16) * cY) + round;

                var b = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light + (uVals * cBlue), 5), zero), maxByte);
                var g = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light - (uVals * cGreenBlue) - (vVals * cGreenRed), 5), zero), maxByte);
                var r = Vector128.Min(Vector128.Max(Vector128.ShiftRightArithmetic(light + (vVals * cRed), 5), zero), maxByte);

                StoreBgra8(b, g, r, maxByte, ref Unsafe.Add(ref dstRef, x * 4));
            }
        }

        for (; x < width; x++)
        {
            var offset = x * 4;
            var light = 298 * (luma[x] - 16);
            var blue = cb[x >> 1] - 128;
            var red = cr[x >> 1] - 128;
            destination[offset] = Color(light + (blue * 516));
            destination[offset + 1] = Color(light - (blue * 100) - (red * 208));
            destination[offset + 2] = Color(light + (red * 409));
            destination[offset + 3] = 255;
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static void StoreBgra8(
        Vector128<short> b, Vector128<short> g, Vector128<short> r, Vector128<short> maxByte, ref byte destination)
    {
        var bgInterleaved = Vector128.Shuffle(Vector128.Narrow(b.AsUInt16(), g.AsUInt16()), interleavePairMask);
        var raInterleaved = Vector128.Shuffle(Vector128.Narrow(r.AsUInt16(), maxByte.AsUInt16()), interleavePairMask);

        var pixels0To3 = Vector128.Shuffle(bgInterleaved, bgLowMask) | Vector128.Shuffle(raInterleaved, raLowMask);
        var pixels4To7 = Vector128.Shuffle(bgInterleaved, bgHighMask) | Vector128.Shuffle(raInterleaved, raHighMask);

        Vector128.StoreUnsafe(pixels0To3, ref destination);
        Vector128.StoreUnsafe(pixels4To7, ref Unsafe.Add(ref destination, 16));
    }

    private static byte[] Jpeg(SKBitmap bitmap)
    {
        using var data = bitmap.PeekPixels().Encode(jpegOptions)
            ?? throw new InvalidDataException("The avatar picture could not be encoded.");
        return data.ToArray();
    }

    private static byte Color(int fixedPoint) => (byte)Math.Clamp((fixedPoint + 128) >> 8, 0, 255);

    #endregion

    #region Nested Types

    private sealed class YuvFrameBuffer
    {
        #region Properties

        public int Width { get; private set; }

        public int Height { get; private set; }

        public int ChromaWidth { get; private set; }

        public bool FullRange { get; private set; }

        public uint Timestamp { get; private set; }

        public bool? Speaking { get; private set; }

        public byte[] YPlane { get; private set; } = [];

        public byte[] UPlane { get; private set; } = [];

        public byte[] VPlane { get; private set; } = [];

        #endregion

        #region Public Methods

        public void CopyFrom(VideoFrame frame, uint timestamp, bool? speaking)
        {
            var width = frame.Width;
            var height = frame.Height;
            var chromaWidth = (width + 1) >> 1;
            var chromaHeight = (height + 1) >> 1;
            var lumaSize = width * height;
            var chromaSize = chromaWidth * chromaHeight;

            if (YPlane.Length < lumaSize)
            {
                YPlane = new byte[lumaSize];
            }

            if (UPlane.Length < chromaSize)
            {
                UPlane = new byte[chromaSize];
            }

            if (VPlane.Length < chromaSize)
            {
                VPlane = new byte[chromaSize];
            }

            for (var y = 0; y < height; y++)
            {
                frame.GetRow(0, y)[..width].CopyTo(YPlane.AsSpan(y * width, width));
            }

            for (var cy = 0; cy < chromaHeight; cy++)
            {
                frame.GetRow(1, cy)[..chromaWidth].CopyTo(UPlane.AsSpan(cy * chromaWidth, chromaWidth));
                frame.GetRow(2, cy)[..chromaWidth].CopyTo(VPlane.AsSpan(cy * chromaWidth, chromaWidth));
            }

            Width = width;
            Height = height;
            ChromaWidth = chromaWidth;
            FullRange = frame.ColorRange is ColorRange.Full;
            Timestamp = timestamp;
            Speaking = speaking;
        }

        #endregion
    }

    /// <summary>
    /// Single-slot double-buffered handoff from H.264 decoding to JPEG encoding. A newer frame replaces an unread one
    /// without allocating, so the encoder always works on the freshest picture.
    /// </summary>
    private sealed class LatestYuvSlot : IDisposable
    {
        #region Private Fields

        private readonly Lock gate = new();

        private readonly SemaphoreSlim available = new(0, 1);

        private YuvFrameBuffer? ready;

        private YuvFrameBuffer? spare;

        private bool signaled;

        private bool completed;

        #endregion

        #region Public Methods

        public YuvFrameBuffer Publish(YuvFrameBuffer filled)
        {
            YuvFrameBuffer recycle;
            var release = false;
            lock (gate)
            {
                if (ready is { } replaced)
                {
                    recycle = replaced;
                }
                else
                {
                    recycle = spare ?? new YuvFrameBuffer();
                    spare = null;
                }

                ready = filled;
                if (!signaled)
                {
                    signaled = true;
                    release = true;
                }
            }

            if (release)
            {
                available.Release();
            }

            return recycle;
        }

        public async ValueTask<YuvFrameBuffer?> TryTake(YuvFrameBuffer returned, CancellationToken cancellationToken)
        {
            while (true)
            {
                lock (gate)
                {
                    if (ready is { } frame)
                    {
                        ready = null;
                        spare = returned;
                        return frame;
                    }

                    if (completed)
                    {
                        return null;
                    }
                }

                await available.WaitAsync(cancellationToken);
                lock (gate)
                {
                    signaled = false;
                }
            }
        }

        public void Complete()
        {
            var release = false;
            lock (gate)
            {
                completed = true;
                if (!signaled)
                {
                    signaled = true;
                    release = true;
                }
            }

            if (release)
            {
                available.Release();
            }
        }

        public void Dispose() => available.Dispose();

        #endregion
    }

    #endregion
}
