namespace Drover.Server.Tests;

public sealed class VoiceCallAvatarLimitsTests
{
    #region Public Methods

    [Theory]
    [InlineData(null, 720, 25)]
    [InlineData("", 720, 25)]
    [InlineData("wide", 720, 25)]
    [InlineData("narrow", 360, 15)]
    public void Only_a_narrow_client_gets_the_smaller_video_cap(
        string? requested,
        int edge,
        int framesPerSecond)
    {
        var limits = VoiceCallEndpoint.SelectAvatarVideoLimits(requested);

        limits.MaxEdge.Should().Be(edge);
        limits.FramesPerSecond.Should().Be(framesPerSecond);
    }

    #endregion
}
