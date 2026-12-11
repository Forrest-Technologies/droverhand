namespace Drover.Adapters.Tests.Voice;

public sealed class AvatarVideoTests
{
    #region Private Fields

    private const string WideRedFrame = """
        AAAAAWdCwB7cGf4jARAAAAMAEAAAAwMg8WL4AAAAAWjODyyAAAABZYiEBLxGKAAKi8cAAS
        jY4AAvrScnJycnJycnJycnJycnJycnJycnJycnJycnJ4A=
        """;

    #endregion

    #region Public Methods

    [Fact]
    public void Rate_conversion_keeps_source_timestamps_for_speech_even_when_it_skips_a_picture()
    {
        var accessUnit = Convert.FromBase64String(WideRedFrame);
        using var avatar = new AvatarVideo();
        List<uint?> timestamps = [];
        for (ushort index = 0; index < 7; index++)
        {
            var packet = new EncodedVideoFrame(VideoCodec.H264, 1, index * 3000u, index, index, true, accessUnit);
            if (avatar.DecodeFrame(packet, out var damaged) is { } picture)
            {
                timestamps.Add(picture.RtpTimestamp);
            }

            damaged.Should().BeFalse();
        }

        timestamps.Should().Equal(0u, 6000u, 9000u, 12000u, 15000u, 18000u);
    }

    [Theory]
    [InlineData(30, 25)]
    [InlineData(25, 15)]
    [InlineData(25, 25)]
    [InlineData(24, 25)]
    public void An_hour_of_pictures_keeps_its_cadence_across_RTP_wrap(int source, int target)
    {
        var cadence = new AvatarFrameCadence(target);
        var timestamp = uint.MaxValue - 90_000;
        var selected = 0;
        for (var second = 1; second <= 3600; second++)
        {
            for (var index = 0; index < source; index++)
            {
                if (cadence.Take(timestamp))
                {
                    selected++;
                }

                timestamp = unchecked(timestamp + (uint)(90_000 / source));
            }

            selected.Should().Be(second * Math.Min(source, target));
        }
    }

    [Fact]
    public void A_pause_does_not_bank_pictures_and_late_frames_do_not_move_the_clock_back()
    {
        var cadence = new AvatarFrameCadence(25);
        cadence.Take(0).Should().BeTrue();
        cadence.Take(6000).Should().BeTrue();
        cadence.Take(90_000).Should().BeTrue();
        cadence.Take(87_000).Should().BeFalse();
        cadence.Take(90_000).Should().BeFalse();
        cadence.Take(93_000).Should().BeFalse();
        cadence.Take(93_600).Should().BeTrue();
    }

    [Fact]
    public void A_narrow_picture_preserves_a_fine_highlight()
    {
        // A two-pixel light stripe at x=201 on a dark 400 x 16 background.
        var accessUnit = Convert.FromBase64String("""
            AAAAAWdCwArZAZ7ARAAAAwAEAAADAMg8SJkgAAAAAWjLgEMsgAAAAWWIhDomKAALBsnJycnJycnJ
            ycnJ/4f+H4OAAIrIAAieMeTk5OTk5OTk5OTk5PA=
            """);
        using var avatar = new AvatarVideo(AvatarVideoLimits.Narrow);
        var bytes = avatar.Decode(new EncodedVideoFrame(VideoCodec.H264, 1, 0, 1, 1, true, accessUnit), out _);
        using var jpeg = SKBitmap.Decode(bytes);
        var contrast = jpeg.GetPixel(181, 7).Red - jpeg.GetPixel(175, 7).Red;
        contrast.Should().BeGreaterThan(140);
    }

    [Fact]
    public void An_Annex_B_avatar_frame_becomes_a_JPEG_any_head_can_draw()
    {
        // An original 32 × 32 red test frame, encoded as a baseline H.264 keyframe.
        var accessUnit = Convert.FromBase64String(
            "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg=");
        var avatar = new AvatarVideo();

        var bytes = avatar.Decode(new EncodedVideoFrame(VideoCodec.H264, 1, 0, 1, 1, true, accessUnit), out var damaged);

        damaged.Should().BeFalse();
        bytes.Should().NotBeNull();
        using var jpeg = SKBitmap.Decode(bytes);
        (jpeg.Width, jpeg.Height).Should().Be((32, 32));
        var color = jpeg.GetPixel(16, 16);
        color.Red.Should().BeGreaterThan(220);
        color.Green.Should().BeLessThan(25);
        color.Blue.Should().BeLessThan(25);
    }

    [Fact]
    public void An_avatar_picture_carries_its_decoded_90_kHz_presentation_timestamp()
    {
        var accessUnit = Convert.FromBase64String(
            "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg=");
        var avatar = new AvatarVideo();

        var picture = avatar.DecodeFrame(
            new EncodedVideoFrame(VideoCodec.H264, 1, 12_345, 1, 1, true, accessUnit), out var damaged);

        damaged.Should().BeFalse();
        picture.Should().NotBeNull();
        picture!.RtpTimestamp.Should().Be(12_345);
        picture.Jpeg.Take(3).Should().Equal(255, 216, 255);
    }

    [Fact]
    public void A_damaged_picture_is_hidden_and_the_next_clean_keyframe_can_be_shown()
    {
        var accessUnit = Convert.FromBase64String(
            "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg=");
        var avatar = new AvatarVideo();

        var broken = avatar.Decode(new EncodedVideoFrame(VideoCodec.H264, 1, 0, 1, 1, true, accessUnit[..47]),
            out var damaged);

        damaged.Should().BeTrue();
        broken.Should().BeNull();
        avatar.Decode(new EncodedVideoFrame(VideoCodec.H264, 1, 9000, 2, 2, true, accessUnit), out damaged)
            .Should().NotBeNull();
        damaged.Should().BeFalse();
    }

    [Fact]
    public void A_narrow_picture_is_at_most_360_pixels_and_15_frames_per_second()
    {
        var accessUnit = Convert.FromBase64String(WideRedFrame);
        var narrow = new AvatarVideo(AvatarVideoLimits.Narrow);
        var full = new AvatarVideo();

        var first = narrow.Decode(
            new EncodedVideoFrame(VideoCodec.H264, 1, 0, 1, 1, true, accessUnit), out var damaged);
        var early = narrow.Decode(
            new EncodedVideoFrame(VideoCodec.H264, 1, 5000, 2, 2, true, accessUnit), out damaged);
        var next = narrow.Decode(
            new EncodedVideoFrame(VideoCodec.H264, 1, 6000, 3, 3, true, accessUnit), out damaged);
        full.Decode(new EncodedVideoFrame(VideoCodec.H264, 1, 0, 1, 1, true, accessUnit), out damaged);
        var fullNext = full.Decode(
            new EncodedVideoFrame(VideoCodec.H264, 1, 5000, 2, 2, true, accessUnit), out damaged);

        using var jpeg = SKBitmap.Decode(first);
        (jpeg.Width, jpeg.Height).Should().Be((360, 2));
        early.Should().BeNull();
        next.Should().NotBeNull();
        fullNext.Should().NotBeNull("the full profile keeps its 25 frame per second limit");
    }

    [Fact]
    public void Repeated_decoded_frames_reuse_buffers_and_preserve_pixel_accuracy()
    {
        var accessUnit = Convert.FromBase64String(WideRedFrame);
        using var avatar = new AvatarVideo(AvatarVideoLimits.Default);

        byte[]? last = null;
        for (uint frame = 0; frame < 30; frame++)
        {
            last = avatar.Decode(
                new EncodedVideoFrame(VideoCodec.H264, 1, frame * 3600, (ushort)(frame + 1), (ushort)(frame + 1), true, accessUnit),
                out var damaged);
            damaged.Should().BeFalse();
            last.Should().NotBeNull();
        }

        using var decoded = SKBitmap.Decode(last);
        (decoded.Width, decoded.Height).Should().Be((400, 2));
        var sample = decoded.GetPixel(200, 1);
        sample.Red.Should().BeGreaterThan(220);
        sample.Green.Should().BeLessThan(25);
        sample.Blue.Should().BeLessThan(25);
    }

    #endregion
}
