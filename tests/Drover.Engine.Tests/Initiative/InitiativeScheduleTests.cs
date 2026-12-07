namespace Drover.Engine.Tests.Initiative;

/// <summary>The moments of a person's initiative that follow their own clock: their brief time and their day.</summary>
public sealed class InitiativeScheduleTests
{
    #region Brief

    [Fact]
    public void The_next_brief_is_the_brief_time_on_the_next_weekday_in_the_persons_zone()
    {
        var thursdayNoon = new DateTimeOffset(2026, 12, 3, 12, 0, 0, TimeSpan.Zero);

        var next = InitiativeSchedule.NextBrief(new(8, 0), TimeZoneInfo.Utc, thursdayNoon);

        next.Should().Be(new DateTimeOffset(2026, 12, 4, 8, 0, 0, TimeSpan.Zero));
    }

    [Fact]
    public void A_brief_time_still_ahead_today_is_today()
    {
        var thursdayEarly = new DateTimeOffset(2026, 12, 3, 6, 0, 0, TimeSpan.Zero);

        InitiativeSchedule.NextBrief(new(8, 0), TimeZoneInfo.Utc, thursdayEarly)
            .Should().Be(new DateTimeOffset(2026, 12, 3, 8, 0, 0, TimeSpan.Zero));
    }

    [Fact]
    public void The_brief_skips_the_weekend()
    {
        var fridayNoon = new DateTimeOffset(2026, 12, 4, 12, 0, 0, TimeSpan.Zero);

        var next = InitiativeSchedule.NextBrief(new(8, 0), TimeZoneInfo.Utc, fridayNoon);

        next.Should().Be(new DateTimeOffset(2026, 12, 7, 8, 0, 0, TimeSpan.Zero));
        next.DayOfWeek.Should().Be(DayOfWeek.Monday);
    }

    [Fact]
    public void The_brief_time_is_read_in_the_persons_zone_not_the_servers()
    {
        var zone = TimeZoneInfo.FindSystemTimeZoneById("Pacific/Auckland");
        var thursdayNoon = new DateTimeOffset(2026, 12, 3, 12, 0, 0, TimeSpan.Zero);

        var next = InitiativeSchedule.NextBrief(new(8, 0), zone, thursdayNoon);

        TimeZoneInfo.ConvertTime(next, zone).TimeOfDay.Should().Be(new TimeSpan(8, 0, 0));
        next.Should().BeAfter(thursdayNoon);
    }

    #endregion

    #region Midnight

    [Fact]
    public void The_persons_day_ends_at_midnight_where_they_are()
    {
        var zone = TimeZoneInfo.FindSystemTimeZoneById("Pacific/Auckland");
        var now = new DateTimeOffset(2026, 12, 3, 6, 0, 0, TimeSpan.Zero);

        var midnight = InitiativeSchedule.NextMidnight(zone, now);

        TimeZoneInfo.ConvertTime(midnight, zone).TimeOfDay.Should().Be(TimeSpan.Zero);
        midnight.Should().Be(new DateTimeOffset(2026, 12, 3, 11, 0, 0, TimeSpan.Zero), "midnight in Auckland, 13 hours ahead of UTC, is 11:00 UTC");
    }

    [Fact]
    public void A_day_the_clocks_change_is_as_long_as_it_is()
    {
        var zone = TimeZoneInfo.FindSystemTimeZoneById("America/New_York");
        var saturdayAfternoon = new DateTimeOffset(2026, 3, 7, 20, 0, 0, TimeSpan.Zero);
        var sundayAfternoon = new DateTimeOffset(2026, 3, 8, 20, 0, 0, TimeSpan.Zero);

        InitiativeSchedule.NextMidnight(zone, saturdayAfternoon).Should().Be(new DateTimeOffset(2026, 3, 8, 5, 0, 0, TimeSpan.Zero));
        InitiativeSchedule.NextMidnight(zone, sundayAfternoon).Should().Be(
            new DateTimeOffset(2026, 3, 9, 4, 0, 0, TimeSpan.Zero),
            "the day the clocks went forward lasted 23 hours, so the next midnight is on summer time");
    }

    #endregion

    #region Quiet Hours

    [Fact]
    public void A_moment_inside_quiet_hours_that_cross_midnight_waits_until_they_end_the_next_morning()
    {
        var quiet = new InitiativeQuietHours(new(21, 0), new(7, 0), "UTC");
        var lateEvening = new DateTimeOffset(2026, 12, 3, 22, 30, 0, TimeSpan.Zero);

        InitiativeSchedule.QuietEnd(quiet, TimeZoneInfo.Utc, lateEvening).Should().Be(new DateTimeOffset(2026, 12, 4, 7, 0, 0, TimeSpan.Zero));
    }

    [Fact]
    public void A_moment_after_midnight_inside_quiet_hours_waits_until_they_end_that_morning()
    {
        var quiet = new InitiativeQuietHours(new(21, 0), new(7, 0), "UTC");
        var earlyMorning = new DateTimeOffset(2026, 12, 4, 3, 0, 0, TimeSpan.Zero);

        InitiativeSchedule.QuietEnd(quiet, TimeZoneInfo.Utc, earlyMorning).Should().Be(new DateTimeOffset(2026, 12, 4, 7, 0, 0, TimeSpan.Zero));
    }

    [Theory]
    [InlineData(7, 0)]
    [InlineData(12, 0)]
    [InlineData(20, 59)]
    public void A_moment_outside_quiet_hours_is_not_held(int hour, int minute)
    {
        var quiet = new InitiativeQuietHours(new(21, 0), new(7, 0), "UTC");
        var moment = new DateTimeOffset(2026, 12, 3, hour, minute, 0, TimeSpan.Zero);

        InitiativeSchedule.QuietEnd(quiet, TimeZoneInfo.Utc, moment).Should().BeNull();
    }

    [Fact]
    public void Quiet_hours_that_start_and_end_together_hold_nothing()
    {
        var none = new InitiativeQuietHours(new(0, 0), new(0, 0), "UTC");

        InitiativeSchedule.QuietEnd(none, TimeZoneInfo.Utc, new DateTimeOffset(2026, 12, 3, 2, 0, 0, TimeSpan.Zero)).Should().BeNull();
    }

    [Fact]
    public void Quiet_hours_are_the_persons_own_in_their_zone()
    {
        var zone = TimeZoneInfo.FindSystemTimeZoneById("Pacific/Auckland");
        var quiet = new InitiativeQuietHours(new(21, 0), new(7, 0), "Pacific/Auckland");
        var noonInAuckland = new DateTimeOffset(2026, 12, 2, 23, 0, 0, TimeSpan.Zero);
        var lateInAuckland = new DateTimeOffset(2026, 12, 3, 9, 30, 0, TimeSpan.Zero);

        InitiativeSchedule.QuietEnd(quiet, zone, noonInAuckland).Should().BeNull("it is noon where the person is");
        InitiativeSchedule.QuietEnd(quiet, zone, lateInAuckland).Should().Be(
            new DateTimeOffset(2026, 12, 3, 18, 0, 0, TimeSpan.Zero),
            "20:30 in Auckland waits for 07:00 there, which is 18:00 UTC");
    }

    #endregion
}
