namespace Drover.Adapters.LiveAvatars;

/// <summary>
/// Decodes the provider's H.264 and sends JPEG frames every client can display. The provider's picture is kept at its
/// own size up to the selected edge limit, so the call shows the face as sharply as the client can receive it.
/// </summary>
internal sealed class AvatarVideo(AvatarVideoLimits? selectedLimits = null)
{
    #region Private Fields

    private readonly H264Decoder decoder = new([]) { ConcealErrors = true };

    private readonly AvatarVideoLimits limits = selectedLimits ?? AvatarVideoLimits.Default;

    private uint? lastFrame;

    #endregion

    #region Constants

    private const int Quality = 85;

    private const int RtpTicksPerSecond = 90_000;

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Public Methods

    public async IAsyncEnumerable<LiveAvatarFrame> Read(
        PeerConnection peer, ILogger logger, [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        var waitingForKeyFrame = true;
        var canRequestKeyFrame = true;
        var loggedDecodeFailure = false;
        long? lastRequest = null;
        await foreach (var frame in peer.ReceiveVideoAsync(cancellationToken))
        {
            LiveAvatarFrame? picture = null;
            try
            {
                // Decode even before an IDR so the decoder can retain separately transmitted parameter sets.
                picture = DecodeFrame(frame, out var damaged, show: !waitingForKeyFrame || frame.IsKeyFrame);
                waitingForKeyFrame = damaged || (waitingForKeyFrame && !frame.IsKeyFrame);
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
            if (waitingForKeyFrame && canRequestKeyFrame && (lastRequest is not { } requested || now - requested >= 1000))
            {
                try
                {
                    peer.RequestVideoKeyFrame(frame.SynchronizationSource);
                    lastRequest = now;
                }
                catch (NotSupportedException)
                {
                    // Picture-loss feedback is optional in the provider's SDP.
                    canRequestKeyFrame = false;
                    logger.LogDebug("The live avatar stream does not support keyframe requests");
                }
            }

            if (picture is not null)
            {
                loggedDecodeFailure = false;
                yield return picture;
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
                var minFrameTicks = (uint)(RtpTicksPerSecond / limits.FramesPerSecond);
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

    #region Private Methods

    private byte[] Encode(VideoFrame frame)
    {
        if (frame.Format is not PixelFormat.Yuv420P)
        {
            throw new NotSupportedException("The avatar video must use 8-bit YUV 4:2:0.");
        }

        using var full = new SKBitmap(frame.Width, frame.Height, SKColorType.Bgra8888, SKAlphaType.Opaque);
        Convert(frame, full);
        var scale = Math.Min(1.0, (double)limits.MaxEdge / Math.Max(frame.Width, frame.Height));
        if (scale >= 1.0)
        {
            return Jpeg(full);
        }

        // A larger picture is filtered down, not sampled, so the face stays smooth instead of jagged.
        var info = new SKImageInfo(
            Math.Max(1, (int)Math.Round(frame.Width * scale)),
            Math.Max(1, (int)Math.Round(frame.Height * scale)),
            SKColorType.Bgra8888,
            SKAlphaType.Opaque);
        using var smaller = full.Resize(info, sampling)
            ?? throw new InvalidDataException("The avatar picture could not be resized.");
        return Jpeg(smaller);
    }

    private static void Convert(VideoFrame frame, SKBitmap bitmap)
    {
        var pixels = bitmap.GetPixelSpan();
        var fullRange = frame.ColorRange is ColorRange.Full;
        for (var y = 0; y < frame.Height; y++)
        {
            var luma = frame.GetRow(0, y);
            var cb = frame.GetRow(1, y / 2);
            var cr = frame.GetRow(2, y / 2);
            var row = y * bitmap.RowBytes;
            for (var x = 0; x < frame.Width; x++)
            {
                var offset = row + (x * 4);
                var light = fullRange ? 256 * luma[x] : 298 * (luma[x] - 16);
                var blue = cb[x / 2] - 128;
                var red = cr[x / 2] - 128;
                pixels[offset] = Color(light + (blue * (fullRange ? 454 : 516)));
                pixels[offset + 1] = Color(light - (blue * (fullRange ? 88 : 100)) - (red * (fullRange ? 183 : 208)));
                pixels[offset + 2] = Color(light + (red * (fullRange ? 359 : 409)));
                pixels[offset + 3] = 255;
            }
        }
    }

    private static byte[] Jpeg(SKBitmap bitmap)
    {
        using var jpeg = bitmap.Encode(SKEncodedImageFormat.Jpeg, Quality);
        return jpeg.ToArray();
    }

    private static byte Color(int fixedPoint) => (byte)Math.Clamp((fixedPoint + 128) >> 8, 0, 255);

    #endregion
}
