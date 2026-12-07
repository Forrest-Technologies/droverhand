namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class MessageTimesTests
{
    #region Public Methods

    [Theory]
    [InlineData(2026, 1, 30, "1 day ago")]
    [InlineData(2026, 1, 1, "30 days ago")]
    [InlineData(2025, 12, 31, "1 month ago")]
    [InlineData(2024, 1, 31, "2 years ago")]
    public void Older_messages_use_calendar_age(int year, int month, int day, string expected)
    {
        var at = new DateTimeOffset(year, month, day, 23, 0, 0, TimeSpan.Zero);
        var now = new DateTimeOffset(2026, 1, 31, 0, 0, 0, TimeSpan.Zero);

        MessageTimes.Label(at, now, TimeZoneInfo.Utc).Should().Be(expected);
    }

    [Fact]
    public void The_local_day_controls_whether_the_label_is_a_clock()
    {
        var at = new DateTimeOffset(2026, 1, 30, 23, 30, 12, TimeSpan.Zero);
        var now = at.AddHours(1);
        var zone = TimeZoneInfo.CreateCustomTimeZone("Test", TimeSpan.FromHours(2), "Test", "Test");

        MessageTimes.Label(at, now, TimeZoneInfo.Utc).Should().Be("1 day ago");
        MessageTimes.Label(at, now, zone).Should().Be("1:30 AM");
        MessageTimes.Full(at, zone).Should().EndWith("(UTC+02:00)");
    }

    [Theory]
    [InlineData(MessageTimeFormat.TwelveHour, "9:40 PM")]
    [InlineData(MessageTimeFormat.TwentyFourHour, "21:40")]
    [InlineData(MessageTimeFormat.Relative, "2m ago")]
    public void Today_uses_the_chosen_format(MessageTimeFormat format, string expected)
    {
        var at = new DateTimeOffset(2026, 1, 31, 21, 40, 0, TimeSpan.Zero);
        MessageTimes.Label(at, at.AddMinutes(2), TimeZoneInfo.Utc, format).Should().Be(expected);
    }

    [Fact]
    public void Relative_time_stays_in_minutes_across_midnight()
    {
        var at = new DateTimeOffset(2026, 1, 31, 23, 59, 0, TimeSpan.Zero);
        MessageTimes.Label(at, at.AddMinutes(2), TimeZoneInfo.Utc, MessageTimeFormat.Relative).Should().Be("2m ago");
    }

    #endregion
}
