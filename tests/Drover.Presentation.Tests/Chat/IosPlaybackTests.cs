namespace Drover.Presentation.Tests.Chat;

public sealed class IosPlaybackTests
{
    #region Public Methods

    [Fact]
    public void Only_speech_that_has_reached_the_output_counts_toward_the_picture_clock()
    {
        var audio = new IosPlayback(1000);
        audio.SetLatency(0.003);
        audio.Queue([0, 128, 0, 64]);
        audio.Queue([0, 0, 0, 192]);
        var output = new float[3];

        audio.Render(output).Should().BeFalse();
        output.Should().Equal(-1f, 0.5f, 0f);
        audio.PlayedMilliseconds.Should().Be(0);
        audio.Render(output).Should().BeFalse();
        output.Should().Equal(-0.5f, 0f, 0f);
        audio.PlayedMilliseconds.Should().Be(3);
        audio.IsPlaying.Should().BeTrue();
        audio.Render(output).Should().BeTrue();
        audio.PlayedMilliseconds.Should().Be(4);
        audio.IsPlaying.Should().BeFalse();
        audio.Render(output).Should().BeFalse();
        audio.PlayedMilliseconds.Should().Be(4);
    }

    [Fact]
    public void Interrupting_an_answer_drops_queued_and_in_flight_samples_but_keeps_what_was_heard()
    {
        var audio = new IosPlayback(24_000);
        audio.SetLatency(0.010);
        audio.Queue(new byte[4800]);
        audio.Render(new float[720]).Should().BeFalse();
        audio.PlayedMilliseconds.Should().Be(20);
        audio.Flush();
        audio.IsPlaying.Should().BeFalse();
        audio.Render(new float[4800]).Should().BeFalse();
        audio.PlayedMilliseconds.Should().Be(20);
        audio.Queue(new byte[480]);
        audio.Render(new float[480]).Should().BeTrue();
        audio.PlayedMilliseconds.Should().Be(30);
    }

    [Theory]
    [InlineData(24_000)]
    [InlineData(44_100)]
    public void An_hour_of_replies_and_silences_never_rounds_per_buffer_or_counts_a_stall(int rate)
    {
        var audio = new IosPlayback(rate);
        var reply = new byte[rate * 2];
        var output = new float[511];
        for (var second = 1; second <= 3600; second++)
        {
            audio.Queue(reply);
            for (var i = 0; i < rate; i += output.Length)
            {
                var drained = audio.Render(output);
                if (drained != (i + output.Length >= rate))
                {
                    Assert.Fail("Drain must happen once at the last speech sample.");
                }
            }

            audio.Render(output).Should().BeFalse();
            audio.PlayedMilliseconds.Should().Be(second * 1000);
        }
    }

    #endregion
}
