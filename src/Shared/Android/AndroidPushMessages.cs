namespace Drover.App.Platforms.Android;

internal sealed class AndroidPushMessages(
    DroverApi api, AndroidPushRegistration registration, ILogger<AndroidPushMessages> logger)
{
    #region Public Methods

    public Task Show(AndroidPushSubscription saved, byte[] payload, CancellationToken cancellationToken) =>
        new PushWakeFlow(api, logger).Show(
            saved,
            saved.Open(payload),
            () => registration.BelongsTo(saved.UserId, saved.Token),
            new AndroidPushNotices(registration, saved),
            cancellationToken);

    public async Task Reply(Intent intent, CancellationToken cancellationToken)
    {
        if (intent.Action is not (AndroidNotifications.ReplyAction or AndroidNotifications.QuickAction)
            || !OperatingSystem.IsAndroidVersionAtLeast(31)
            || AndroidApplication.Context.GetSystemService(Context.KeyguardService) is not KeyguardManager keyguard
            || keyguard.IsDeviceLocked
            || AndroidNotifications.ReadTarget(intent) is not { Space: { } space } target
            || !await registration.BelongsTo(target.User, target.Registration))
        {
            return;
        }

        var quick = intent.Action == AndroidNotifications.QuickAction;
        var draft = quick ? null : RemoteInput.GetResultsFromIntent(intent)?
            .GetCharSequence(AndroidNotifications.ReplyText)?.ToString();
        var key = intent.GetStringExtra("choice") ?? string.Empty;
        var parsed = Guid.TryParse(intent.GetStringExtra("subject"), out var id);
        if (quick ? !parsed || key is not ("good" or "love" or "deny") : string.IsNullOrWhiteSpace(draft))
        {
            return;
        }

        MessageResponse? sent = null;
        var confirmed = false;
        try
        {
            if ((await api.GetSession(cancellationToken))?.UserId != target.User)
            {
                await registration.WhileRegistered(target.User, target.Registration,
                    () => AndroidNotifications.Dismiss(target));
                return;
            }

            if (!await registration.BelongsTo(target.User, target.Registration) || keyguard.IsDeviceLocked)
            {
                return;
            }

            if (quick)
            {
                if (!AndroidNotifications.IsLatest(target, id, key))
                {
                    return;
                }

                if (key == "deny")
                {
                    await api.DecideToolCall(space, id, approved: false, cancellationToken: cancellationToken);
                }
                else
                {
                    await api.React(space, target.Thread, id, key, cancellationToken);
                }

                confirmed = true;
            }
            else
            {
                var response = await api.SendMessage(space, target.Thread, draft!.Trim(), BusyModes.Queue,
                    cancellationToken: cancellationToken);
                sent = response.Message;
            }
        }
        catch (Exception exception) when (exception is HttpRequestException or DroverApiException or OperationCanceledException)
        {
            logger.LogWarning("DroverHand could not confirm a notification action");
        }

        await registration.WhileRegistered(target.User, target.Registration,
            () =>
            {
                if (quick)
                {
                    AndroidNotifications.ActionResult(target, id, key, confirmed);
                }
                else
                {
                    AndroidNotifications.ShowReplyResult(target, draft!, sent);
                }
            });
    }

    #endregion
}
