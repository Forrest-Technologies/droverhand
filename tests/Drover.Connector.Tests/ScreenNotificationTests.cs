namespace Drover.Connector.Tests;

/// <summary>
/// The notifications a bot reads from a phone: which are sent, which never are, how each is cleaned and cut, and what
/// is said when the person has not allowed it. Every app, title and text below is a sample.
/// </summary>
public sealed class ScreenNotificationTests : IDisposable
{
    #region Private Fields

    private static readonly ScreenCaller phone = new(Guid.Parse("22222222-2222-2222-2222-222222222222"), "Sam's phone", "Sam");

    private static readonly string runA = new('a', 32);

    private static readonly string talkA = new('c', 32);

    private static readonly DateTimeOffset noon = new(2026, 12, 11, 12, 0, 0, TimeSpan.Zero);

    private readonly FakeScreen screen = new();

    private readonly FakeTimeProvider clock = new(noon);

    private readonly RecordingLogger log = new();

    private readonly ScreenJobs jobs;

    #endregion

    #region Constructors

    public ScreenNotificationTests() => jobs = Phone();

    #endregion

    #region Public Methods

    public void Dispose() => jobs.Dispose();

    #endregion

    #region What Is Sent

    [Fact]
    public async Task Notifications_come_with_app_title_text_and_time_newest_first()
    {
        screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, "Sam (sample)", "Lunch at one? (sample)", noon.AddMinutes(-30)));
        screen.Posted.Add(new ScreenNotification("Notes", FakeScreen.NotesApp, "Reminder (sample)", null, noon.AddMinutes(-5)));

        var outcome = await Read();

        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().BeNull();
        var result = outcome.Result.Deserialize<LocalScreenNotificationsResult>()!;
        result.Truncated.Should().BeFalse();
        result.Notifications.Should().Equal(
            new LocalScreenNotification("Notes", "Reminder (sample)", null, noon.AddMinutes(-5)),
            new LocalScreenNotification("Mail", "Sam (sample)", "Lunch at one? (sample)", noon.AddMinutes(-30)));
    }

    [Fact]
    public async Task A_notification_of_a_refused_app_is_never_sent_and_nothing_says_it_was_left_out()
    {
        screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, "Inbox (sample)", "One new message (sample)", noon));
        screen.Posted.Add(new ScreenNotification("Passwords (sample)", "com.sample.passwords", "Code 000000 (sample)", "Your one-time code (sample)", noon));
        screen.Posted.Add(new ScreenNotification("Bank (sample)", "com.sample.bank", "Balance (sample)", "A payment arrived (sample)", noon));
        screen.Posted.Add(new ScreenNotification("DroverHand Companion", "com.forresttechnologies.drover.companion", "Sample bot needs your yes", null, noon));
        screen.Posted.Add(new ScreenNotification("Android System", "android", "Battery (sample)", null, noon));
        screen.Posted.Add(new ScreenNotification("Nameless (sample)", null, "From an app the system does not name (sample)", null, noon));

        var outcome = await Read();

        var raw = outcome.Result.GetRawText();
        outcome.Result.Deserialize<LocalScreenNotificationsResult>()!.Notifications.Select(notification => notification.App).Should().Equal("Mail");
        outcome.Result.Deserialize<LocalScreenNotificationsResult>()!.Truncated.Should().BeFalse();
        raw.Should().NotContain("000000").And.NotContain("payment").And.NotContain("yes").And.NotContain("Battery").And.NotContain("does not name");
        outcome.Result.EnumerateObject().Select(property => property.Name).Should().Equal("notifications", "truncated");
    }

    [Fact]
    public async Task Turning_the_refused_apps_off_lifts_only_the_ones_a_person_may_lift_on_a_phone()
    {
        using var lifted = Phone(ScreenChoices.Safe with { RefuseApps = false });
        screen.Posted.Add(new ScreenNotification("Bank (sample)", "com.sample.bank", "Balance (sample)", null, noon));
        screen.Posted.Add(new ScreenNotification("DroverHand Companion", "com.forresttechnologies.drover.companion", "A question", null, noon));
        screen.Posted.Add(new ScreenNotification("Android System", "android", "Battery (sample)", null, noon));
        screen.Posted.Add(new ScreenNotification("Nameless (sample)", null, "Unnamed (sample)", null, noon));

        var outcome = await Read(lifted);

        outcome.Result.Deserialize<LocalScreenNotificationsResult>()!.Notifications.Select(notification => notification.App)
            .Should().Equal("Bank (sample)");
    }

    [Fact]
    public async Task A_notification_that_looks_like_a_code_or_a_secret_keeps_its_app_and_time_and_loses_its_words()
    {
        var code = new string('7', 6);
        var link = $"https://{"example.test"}/reset?{"token"}={new string('a', 24)}";
        screen.Posted.Add(new ScreenNotification("Messages", FakeScreen.MailApp, "Sample sender", $"{"G"}-{code} is your {"Sample"} verification code", noon));
        screen.Posted.Add(new ScreenNotification("Notes", FakeScreen.NotesApp, "Reset your password", $"Open {link} to choose a new one", noon.AddMinutes(-1)));
        screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, "Lunch (sample)", "At one (sample)", noon.AddMinutes(-2)));

        var outcome = await Read();

        var result = outcome.Result.Deserialize<LocalScreenNotificationsResult>()!;
        result.Notifications.Should().Equal(
            new LocalScreenNotification("Messages", NotificationSecrets.HiddenSentence, null, noon),
            new LocalScreenNotification("Notes", NotificationSecrets.HiddenSentence, null, noon.AddMinutes(-1)),
            new LocalScreenNotification("Mail", "Lunch (sample)", "At one (sample)", noon.AddMinutes(-2)));
        outcome.Result.GetRawText().Should().NotContain(code).And.NotContain("reset").And.NotContain("Reset");
    }

    [Fact]
    public async Task A_title_and_a_text_are_cleaned_to_one_line_and_cut()
    {
        var long500 = new string('x', ConnectorLimits.MaxNotificationCharacters);
        screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, "Line one\n\nline\ttwo\u0007​ (sample)", $"{long500}y", noon));
        screen.Posted.Add(new ScreenNotification("Notes", FakeScreen.NotesApp, "  \n ", $"{long500}", noon.AddSeconds(-1)));

        var result = (await Read()).Result.Deserialize<LocalScreenNotificationsResult>()!;

        result.Notifications[0].Title.Should().Be("Line one line two (sample)");
        result.Notifications[0].Text.Should().Be($"{long500}...");
        result.Notifications[1].Title.Should().BeNull("nothing but white space is nothing");
        result.Notifications[1].Text.Should().Be(long500, "a text of exactly the limit is not cut");
    }

    [Fact]
    public async Task Only_the_newest_fifty_are_sent_and_the_result_says_more_were_showing()
    {
        for (var minute = 0; minute < ConnectorLimits.MaxNotifications + 3; minute++)
        {
            screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, $"Message {minute} (sample)", null, noon.AddMinutes(-minute)));
        }

        var result = (await Read()).Result.Deserialize<LocalScreenNotificationsResult>()!;

        result.Truncated.Should().BeTrue();
        result.Notifications.Should().HaveCount(ConnectorLimits.MaxNotifications);
        result.Notifications[0].Title.Should().Be("Message 0 (sample)");
        result.Notifications[^1].Title.Should().Be($"Message {ConnectorLimits.MaxNotifications - 1} (sample)");
    }

    [Fact]
    public async Task No_notifications_is_an_empty_list_and_not_an_error()
    {
        var outcome = await Read();

        outcome.IsError.Should().BeFalse();
        outcome.Result.Deserialize<LocalScreenNotificationsResult>()!.Notifications.Should().BeEmpty();
    }

    #endregion

    #region What Is Refused

    [Fact]
    public async Task Without_the_persons_permission_the_refusal_says_where_to_turn_it_on()
    {
        screen.NotificationAccessOff = true;

        var outcome = await Read();

        outcome.IsError.Should().BeTrue();
        var sentence = outcome.Result.GetProperty("error").GetString();
        sentence.Should().Be(PhoneGuide.NotificationAccessSentence);
        sentence.Should().Contain("Settings").And.Contain("Notification access").And.Contain("DroverHand Companion");
    }

    [Fact]
    public async Task A_locked_phone_and_a_paused_screen_send_no_notification()
    {
        screen.Posted.Add(new ScreenNotification("Mail", FakeScreen.MailApp, "Inbox (sample)", null, noon));
        screen.IsLocked = true;

        var locked = await Read();
        screen.IsLocked = false;
        jobs.Pause();
        var paused = await Read();

        locked.Result.GetProperty("error").GetString().Should().Be("Sam's phone is locked.");
        paused.Result.GetProperty("error").GetString().Should().Be(ScreenJobs.PausedSentence("Sam", "Sam's phone"));
        screen.Calls.Count(call => call.Name == "notifications").Should().Be(0, "neither reached the screen");
    }

    [Fact]
    public async Task A_computer_that_cannot_list_notifications_says_so_in_words()
    {
        using var desktop = new ScreenJobs(new BareScreen(), log, clock, null, null, ScreenLimits.For("linux"));

        var outcome = await Read(desktop);

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().Be(ScreenNotifications.NotOnThisComputerSentence);
    }

    [Fact]
    public async Task A_job_without_its_run_and_conversation_is_refused_before_the_screen()
    {
        var outcome = await jobs.Do(ConnectorJobKinds.ScreenNotifications, JsonSerializer.SerializeToElement(new LocalScreenJob("not a run", talkA)), phone, Token);

        outcome.Result.GetProperty("error").GetString().Should().Be(ScreenJobs.IncompleteSentence);
        screen.Calls.Should().BeEmpty();
    }

    [Fact]
    public void Notifications_are_a_screen_job_and_print_nothing_of_what_they_say()
    {
        ScreenJobs.IsScreenJob(ConnectorJobKinds.ScreenNotifications).Should().BeTrue();
        new ScreenNotification("Mail", FakeScreen.MailApp, "Secret title (sample)", "Secret text (sample)", noon).ToString()
            .Should().NotContain("Secret");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private ScreenJobs Phone(ScreenChoices? choices = null) =>
        new(screen, log, clock, null, null, ScreenLimits.For("android"), TimeSpan.Zero) { Choices = choices ?? ScreenChoices.Safe };

    private Task<LocalJobOutcome> Read(ScreenJobs? on = null) =>
        (on ?? jobs).Do(ConnectorJobKinds.ScreenNotifications, JsonSerializer.SerializeToElement(new LocalScreenJob(runA, talkA)), phone, Token);

    #endregion

    #region Nested Types

    /// <summary>A screen that offers no notifications, as a desktop's does: every member but the ones a read job calls says no.</summary>
    private sealed class BareScreen : IScreen
    {
        #region Interface Implementations

        public Task<ScreenSize> Size(CancellationToken cancellationToken) => Task.FromResult(new ScreenSize(1, 1));

        public Task<bool> Locked(CancellationToken cancellationToken) => Task.FromResult(false);

        public Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task<string?> Focused(CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken) =>
            throw new NotSupportedException();

        public Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken) => throw new NotSupportedException();

        public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

        #endregion
    }

    #endregion
}
