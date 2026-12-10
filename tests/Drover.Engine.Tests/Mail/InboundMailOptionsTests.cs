namespace Drover.Engine.Tests.Mail;

/// <summary>
/// The mailbox settings: whether this server hands out addresses, and how often the reader asks for mail. The interval
/// is the operator's setting and is never shorter than the minimum, so it is never written into code.
/// </summary>
public sealed class InboundMailOptionsTests
{
    #region Tests

    [Fact]
    public void A_server_with_no_domain_hands_out_no_address()
    {
        new InboundMailOptions().IsConfigured.Should().BeFalse();
        new InboundMailOptions { Domain = "  " }.IsConfigured.Should().BeFalse();
        new InboundMailOptions { Domain = "mail.example.test" }.IsConfigured.Should().BeTrue();
    }

    [Fact]
    public void The_poll_interval_is_the_setting_and_never_below_the_minimum()
    {
        new InboundMailOptions { PollSeconds = 90 }.Interval.Should().Be(TimeSpan.FromSeconds(90));
        new InboundMailOptions { PollSeconds = 1 }.Interval.Should().Be(
            TimeSpan.FromSeconds(InboundMailOptions.MinimumPollSeconds), "a server is not asked to read faster than the floor");
    }

    #endregion
}
