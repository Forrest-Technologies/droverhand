namespace Drover.Companion;

/// <summary>
/// The companion's notifications: the one that stays while this phone's screen is offered, with Stop or Resume, and
/// the question a bot's first action in an app asks, with its three answers. Their buttons come back through
/// <see cref="NoticeReceiver"/>, which only this app can send to. A bot cannot press them: the notification shade is
/// the system's interface, which no bot is let into.
/// </summary>
public sealed class ScreenNotices(Context context)
{
    #region Private Fields

    private readonly ConcurrentDictionary<int, TaskCompletionSource<ScreenAppAnswer>> open = new();

    private int lastQuestion = FirstQuestionId;

    #endregion

    #region Constants

    public const string StopAction = "com.forresttechnologies.drover.companion.STOP";

    public const string ResumeAction = "com.forresttechnologies.drover.companion.RESUME";

    public const string AnswerAction = "com.forresttechnologies.drover.companion.ANSWER";

    public const string StatusGoneAction = "com.forresttechnologies.drover.companion.STATUS_GONE";

    public const string QuestionGoneAction = "com.forresttechnologies.drover.companion.QUESTION_GONE";

    public const string QuestionExtra = "question";

    public const string AnswerExtra = "answer";

    private const string StatusChannel = "screen";

    private const string QuestionChannel = "questions";

    private const int StatusId = 1;

    private const int FirstQuestionId = 100;

    #endregion

    #region Properties

    /// <summary>True when Android shows this app's notifications, without which no screen is offered.</summary>
    public bool Allowed => Manager?.AreNotificationsEnabled() is true;

    private NotificationManager? Manager => context.GetSystemService(Context.NotificationService) as NotificationManager;

    #endregion

    #region Public Methods

    /// <summary>Shows or renews the notification that stays: what the screen is doing, and Stop, or Resume while paused.</summary>
    public void ShowStatus(ScreenStatus status)
    {
        if (Manager is not { } manager)
        {
            return;
        }

        Channel(manager, StatusChannel, "Screen in use", NotificationImportance.Low);
        using var builder = new Notification.Builder(context, StatusChannel);
        builder
            .SetSmallIcon(Resource.Drawable.companion_notification)
            .SetContentTitle("DroverHand Companion")
            .SetContentText(PhoneGuide.StatusWords(status))
            .SetOngoing(true)
            .SetOnlyAlertOnce(true)
            .SetContentIntent(Open())
            .SetDeleteIntent(Send(StatusGoneAction, StatusId))
            .AddAction(Button(
                status.Paused ? PhoneGuide.ResumeWords : PhoneGuide.StopWords,
                Send(status.Paused ? ResumeAction : StopAction, StatusId)));
        manager.Notify(StatusId, builder.Build());
    }

    public void HideStatus() => Manager?.Cancel(StatusId);

    /// <summary>
    /// Asks the person about an app and answers with their choice, however long they take. A question swiped away,
    /// or one Android will not show, allows nothing: the app asks again at the bot's next action in it.
    /// </summary>
    public async Task<ScreenAppAnswer> Ask(ScreenAppQuestion question, CancellationToken cancellationToken)
    {
        if (Manager is not { } manager || !Allowed)
        {
            throw new InvalidOperationException("Notifications are off, so the person cannot be asked.");
        }

        var id = Interlocked.Increment(ref lastQuestion);
        var answered = new TaskCompletionSource<ScreenAppAnswer>(TaskCreationOptions.RunContinuationsAsynchronously);
        open[id] = answered;

        try
        {
            // The whole phone is asked about once per conversation: Allow lasts for it, and nothing is kept.
            var wholeScreen = question.AppId == ScreenJobs.WholeScreenId;
            Channel(manager, QuestionChannel, "Questions from bots", NotificationImportance.High);
            using var builder = new Notification.Builder(context, QuestionChannel);
            builder
                .SetSmallIcon(Resource.Drawable.companion_notification)
                .SetContentTitle(ScreenJobs.NeedsYesSentence(question.Bot, question.App))
                .SetContentText(wholeScreen ? PhoneGuide.TakeOverQuestionWords : "Allow once lasts for this conversation. Always allow is kept on this phone.")
                .SetAutoCancel(false)
                .SetDeleteIntent(Send(QuestionGoneAction, id))
                .AddAction(Button("Don't allow", Send(AnswerAction, id, ScreenAppAnswer.DontAllow)));

            if (!wholeScreen)
            {
                builder.AddAction(Button("Always allow", Send(AnswerAction, id, ScreenAppAnswer.AlwaysAllow)));
            }

            builder.AddAction(Button(wholeScreen ? "Allow" : "Allow once", Send(AnswerAction, id, ScreenAppAnswer.AllowOnce)));
            manager.Notify(id, builder.Build());

            await using var stop = cancellationToken.Register(() => answered.TrySetCanceled(cancellationToken));
            return await answered.Task;
        }
        finally
        {
            open.TryRemove(id, out _);
            manager.Cancel(id);
        }
    }

    /// <summary>The person pressed one of a question's three buttons.</summary>
    public void Answer(int question, ScreenAppAnswer answer)
    {
        if (open.TryGetValue(question, out var answered))
        {
            answered.TrySetResult(answer);
        }
    }

    /// <summary>The person swiped a question away without answering: nothing is allowed, and the app asks again.</summary>
    public void Dismissed(int question)
    {
        if (open.TryGetValue(question, out var answered))
        {
            answered.TrySetCanceled();
        }
    }

    /// <summary>Takes down everything the companion shows, as when its service is turned off.</summary>
    public void Clear()
    {
        foreach (var question in open.Keys)
        {
            Dismissed(question);
        }

        HideStatus();
    }

    #endregion

    #region Private Methods

    private static void Channel(NotificationManager manager, string id, string name, NotificationImportance importance)
    {
        using var channel = new NotificationChannel(id, name, importance);
        manager.CreateNotificationChannel(channel);
    }

    private static Notification.Action Button(string words, PendingIntent pressed) =>
        new Notification.Action.Builder(null as Android.Graphics.Drawables.Icon, words, pressed).Build();

    private PendingIntent Open()
    {
        var intent = new Intent(context, typeof(MainActivity));
        intent.SetFlags(ActivityFlags.NewTask | ActivityFlags.SingleTop);
        return PendingIntent.GetActivity(context, 0, intent, PendingIntentFlags.Immutable | PendingIntentFlags.UpdateCurrent)!;
    }

    /// <summary>A button's intent: to this app's own receiver by its class, so no other app can send or read it.</summary>
    private PendingIntent Send(string action, int id, ScreenAppAnswer? answer = null)
    {
        var intent = new Intent(context, typeof(NoticeReceiver));
        intent.SetAction(action);
        intent.PutExtra(QuestionExtra, id);

        if (answer is { } chosen)
        {
            intent.PutExtra(AnswerExtra, (int)chosen);
        }

        // Each button of each notification is its own intent: the request code tells them apart.
        var request = (id * 4) + (answer is { } which ? (int)which + 1 : 0);
        return PendingIntent.GetBroadcast(context, request, intent, PendingIntentFlags.Immutable | PendingIntentFlags.UpdateCurrent)!;
    }

    #endregion
}


/// <summary>
/// Takes the presses on the companion's notifications. It is not exported, so only this app's own notifications
/// reach it.
/// </summary>
[BroadcastReceiver(Exported = false)]
public sealed class NoticeReceiver : BroadcastReceiver
{
    #region Overrides

    public override void OnReceive(Context? context, Intent? intent)
    {
        if (context is null || intent?.Action is not { } action)
        {
            return;
        }

        var companion = Companion.Of(context);
        var question = intent.GetIntExtra(ScreenNotices.QuestionExtra, 0);

        switch (action)
        {
            case ScreenNotices.StopAction:
                companion.Pause();
                break;
            case ScreenNotices.ResumeAction:
                companion.Resume();
                break;
            case ScreenNotices.StatusGoneAction:
                companion.Show();
                break;
            case ScreenNotices.QuestionGoneAction:
                companion.Notices.Dismissed(question);
                break;
            case ScreenNotices.AnswerAction when Enum.IsDefined((ScreenAppAnswer)intent.GetIntExtra(ScreenNotices.AnswerExtra, -1)):
                companion.Notices.Answer(question, (ScreenAppAnswer)intent.GetIntExtra(ScreenNotices.AnswerExtra, -1));
                break;
            default:
                break;
        }
    }

    #endregion
}
