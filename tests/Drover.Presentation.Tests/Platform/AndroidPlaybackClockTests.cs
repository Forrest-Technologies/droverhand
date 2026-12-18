namespace Drover.Presentation.Tests.Platform;

public sealed class AndroidPlaybackClockTests
{
    #region Public Methods

    [Fact]
    public void A_frame_committed_for_the_future_is_not_counted_before_it_is_audible()
    {
        var clock = new AndroidPlaybackClock(1_000);

        var played = clock.Frames(500, 100, 1_000_000_000, true,
            new(100, 1_200_000_000));

        played.Should().Be(0);
        clock.Frames(500, 150, 1_250_000_000, false, null).Should().Be(150);
    }

    [Fact]
    public void An_unavailable_timestamp_uses_the_playback_head_and_is_asked_for_again()
    {
        var clock = new AndroidPlaybackClock(1_000);

        clock.ShouldQueryTimestamp(1_000_000_000).Should().BeTrue();
        clock.Frames(500, 125, 1_000_000_000, true, null).Should().Be(125);
        clock.ShouldQueryTimestamp(1_050_000_000).Should().BeFalse();
        clock.ShouldQueryTimestamp(1_100_000_000).Should().BeTrue();
    }

    [Fact]
    public void A_stable_timestamp_is_extrapolated_and_sampled_infrequently()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(1_000, 100, 1_000_000_000, true, new(100, 1_000_000_000));
        clock.Frames(1_000, 200, 1_100_000_000, true, new(200, 1_100_000_000));

        clock.ShouldQueryTimestamp(10_000_000_000).Should().BeFalse();
        clock.ShouldQueryTimestamp(11_100_000_000).Should().BeTrue();
        clock.Frames(1_000, 350, 1_250_000_000, false, null).Should().Be(350);
    }

    [Fact]
    public void Playback_never_moves_back_and_reset_starts_a_new_track_clock()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(1_000, 400, 1_000_000_000, true, new(400, 1_000_000_000)).Should().Be(400);
        clock.Frames(1_000, 300, 1_100_000_000, true, new(300, 1_100_000_000)).Should().Be(400);

        clock.Reset();

        clock.Frames(1_000, 0, 2_000_000_000, false, null).Should().Be(0);
        clock.ShouldQueryTimestamp(2_000_000_000).Should().BeTrue();
    }

    [Fact]
    public void A_stalled_playback_head_stops_timestamp_extrapolation()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(1_000, 100, 1_000_000_000, true, new(100, 1_000_000_000));

        clock.Frames(1_000, 100, 5_000_000_000, false, null).Should().Be(100);
    }

    [Fact]
    public void A_new_playback_burst_requests_a_fresh_hardware_timestamp()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(1_000, 100, 1_000_000_000, true, new(100, 1_000_000_000));
        clock.Frames(1_000, 200, 1_100_000_000, true, new(200, 1_100_000_000));
        clock.ShouldQueryTimestamp(2_000_000_000).Should().BeFalse();

        clock.Restart(2_000_000_000);

        clock.ShouldQueryTimestamp(2_000_000_000).Should().BeTrue();
    }

    [Fact]
    public void Frames_consumed_during_a_blocking_write_advance_to_the_offered_end()
    {
        var clock = new AndroidPlaybackClock(1_000);

        clock.Frames(200, 125, 1_000_000_000, true, new(125, 1_000_000_000)).Should().Be(125);
    }

    [Fact]
    public void A_track_position_beyond_every_offered_frame_stops_at_the_known_end()
    {
        var clock = new AndroidPlaybackClock(1_000);

        clock.Frames(100, 125, 1_000_000_000, true, new(125, 1_000_000_000)).Should().Be(100);
    }

    [Fact]
    public void Polling_before_the_first_write_does_not_consume_the_new_bursts_timestamp_query()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(100, 100, 1_000_000_000, true, new(100, 1_000_000_000));
        clock.Restart(2_000_000_000);

        clock.Frames(100, 100, 2_000_000_000, true, new(100, 1_000_000_000)).Should().Be(100);
        clock.ShouldQueryTimestamp(2_010_000_000).Should().BeTrue();
        clock.Frames(500, 180, 2_010_000_000, true, new(180, 2_100_000_000)).Should().Be(100);
    }

    [Fact]
    public void An_old_hardware_timestamp_cannot_advance_a_new_burst()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(100, 100, 1_000_000_000, true, new(100, 1_000_000_000));
        clock.Restart(2_000_000_000);

        clock.Frames(500, 180, 2_010_000_000, true, new(100, 1_000_000_000)).Should().Be(100);
        clock.Frames(500, 200, 2_050_000_000, false, null).Should().Be(100);
        clock.Frames(500, 250, 2_110_000_000, true, new(220, 2_150_000_000)).Should().Be(180);
    }

    [Fact]
    public void An_underrun_invalidates_the_stable_clock_even_without_a_drain_callback()
    {
        var clock = new AndroidPlaybackClock(1_000);
        clock.Frames(500, 100, 1_000_000_000, true, new(100, 1_000_000_000));
        clock.Frames(500, 200, 1_100_000_000, true, new(200, 1_100_000_000));
        clock.ShouldQueryTimestamp(2_000_000_000).Should().BeFalse();

        clock.ObserveUnderruns(1, 2_000_000_000);
        clock.ShouldQueryTimestamp(2_000_000_000).Should().BeTrue();
        clock.Frames(500, 260, 2_000_000_000, true, new(200, 1_100_000_000)).Should().Be(200);
        clock.ObserveUnderruns(1, 2_100_000_000);
        clock.Frames(500, 300, 2_100_000_000, true, new(200, 1_100_000_000)).Should().Be(300);
    }

    #endregion
}
