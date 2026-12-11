namespace Drover.Connector;

/// <summary>
/// What a bot is sent of the notifications showing on a person's own phone: only those of apps no limit keeps bots
/// out of, newest first, each field cleaned and cut, the words of one that looks like a code or a secret replaced, and no more than <see cref="ConnectorLimits.MaxNotifications"/>.
/// Pure: it reads the notifications it is given and nothing else, so what is left out is decided here and nowhere
/// downstream.
/// </summary>
public static class ScreenNotifications
{
    #region Constants

    public const string NotOnThisComputerSentence =
        "Only an Android phone or tablet lets a bot read its notifications. This computer does not.";

    private const string Cut = "...";

    #endregion

    #region Public Methods

    /// <summary>
    /// The notifications a bot may be sent. <paramref name="refused"/> is true for one whose app no bot is let into,
    /// which never leaves this computer, and nothing in the result says how many it left out.
    /// </summary>
    public static LocalScreenNotificationsResult Shape(IEnumerable<ScreenNotification> showing, Func<ScreenNotification, bool> refused)
    {
        List<ScreenNotification> allowed =
        [
            .. showing
                .Where(notification => notification is not null && !refused(notification))
                .OrderByDescending(notification => notification.Time),
        ];

        return new LocalScreenNotificationsResult(
            [.. allowed.Take(ConnectorLimits.MaxNotifications).Select(Sent)],
            allowed.Count > ConnectorLimits.MaxNotifications);
    }

    /// <summary>
    /// A title or text as one line a model reads: control and format characters go, white space becomes single
    /// spaces, and a longer one is cut and ends "...". Null when nothing is left.
    /// </summary>
    public static string? Clean(string? written)
    {
        if (string.IsNullOrWhiteSpace(written))
        {
            return null;
        }

        var cleaned = new StringBuilder(Math.Min(written.Length, ConnectorLimits.MaxNotificationCharacters));
        var gap = false;

        foreach (var rune in written.EnumerateRunes())
        {
            if (Rune.IsWhiteSpace(rune))
            {
                gap = cleaned.Length > 0;
                continue;
            }

            if (Rune.GetUnicodeCategory(rune) is UnicodeCategory.Control or UnicodeCategory.Format or UnicodeCategory.Surrogate
                or UnicodeCategory.PrivateUse or UnicodeCategory.OtherNotAssigned or UnicodeCategory.LineSeparator
                or UnicodeCategory.ParagraphSeparator)
            {
                continue;
            }

            if (cleaned.Length + (gap ? 1 : 0) + rune.Utf16SequenceLength > ConnectorLimits.MaxNotificationCharacters)
            {
                return $"{cleaned}{Cut}";
            }

            if (gap)
            {
                cleaned.Append(' ');
                gap = false;
            }

            cleaned.Append(rune);
        }

        return cleaned.Length == 0 ? null : cleaned.ToString();
    }

    #endregion

    #region Private Methods

    private static LocalScreenNotification Sent(ScreenNotification notification)
    {
        var app = ScreenJobs.Shown(notification.App, "An app");

        return NotificationSecrets.LooksSecret(notification.Title, notification.Text)
            ? new LocalScreenNotification(app, NotificationSecrets.HiddenSentence, null, notification.Time)
            : new LocalScreenNotification(app, Clean(notification.Title), Clean(notification.Text), notification.Time);
    }

    #endregion
}
