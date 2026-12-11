namespace Drover.Companion;

/// <summary>
/// The notification listener the person turns on in Android's settings, under "Notification access". While it is on,
/// the companion can read the notifications showing now: the app, the title, the text and the time of each, and
/// nothing else. It cannot dismiss or answer one, and it reads none as they arrive: it is asked when a bot asks
/// (<see cref="PhoneScreen.Notifications"/>). Which of them a bot is sent is decided by
/// <see cref="ScreenNotifications"/>, never here. Turning it off ends the reading at once.
/// </summary>
[Service(
    Name = "com.forresttechnologies.drover.companion.NotificationReader",
    Label = "DroverHand Companion",
    Permission = Android.Manifest.Permission.BindNotificationListenerService,
    Exported = true)]
[IntentFilter(["android.service.notification.NotificationListenerService"])]
public sealed class NotificationReader : NotificationListenerService
{
    #region Overrides

    public override void OnListenerConnected()
    {
        base.OnListenerConnected();
        Companion.Of(this).ReaderStarted(this);
    }

    public override void OnListenerDisconnected()
    {
        Companion.Of(this).ReaderStopped(this);
        base.OnListenerDisconnected();
    }

    #endregion

    #region Public Methods

    /// <summary>
    /// The notifications showing now, but for the summary of a group, which only counts the notifications under it.
    /// <paramref name="appName"/> is what the phone shows for a package.
    /// </summary>
    public IReadOnlyList<ScreenNotification> Showing(Func<string, string> appName)
    {
        List<ScreenNotification> showing = [];

        foreach (var posted in GetActiveNotifications() ?? [])
        {
            if (posted?.Notification is not { } notification || posted.PackageName is not { } package
                || notification.Flags.HasFlag(NotificationFlags.GroupSummary))
            {
                continue;
            }

            var extras = notification.Extras;
            var text = extras?.GetCharSequence(Notification.ExtraBigText) ?? extras?.GetCharSequence(Notification.ExtraText);
            showing.Add(new ScreenNotification(
                appName(package),
                package,
                extras?.GetCharSequence(Notification.ExtraTitle)?.ToString(),
                text?.ToString(),
                DateTimeOffset.FromUnixTimeMilliseconds(posted.PostTime)));
        }

        return showing;
    }

    #endregion
}
