namespace Drover.App.Platforms.Android;

/// <summary>
/// Takes what another app shares to Drover: words, files, or both. The files are copied into the app's cache at
/// once, while Android still lets this app read them, and nothing leaves the phone until the person has chosen a
/// conversation and sent the draft.
/// </summary>
public sealed class AndroidShares(
    ShareInbox inbox,
    SessionState session,
    ToastService toasts,
    IncomingNavigation navigation,
    ILogger<AndroidShares> logger)
{
    #region Private Fields

    private const string Folder = "shared-in";

    #endregion

    #region Public Methods

    public static bool IsShare(Intent? intent) => intent?.Action is Intent.ActionSend or Intent.ActionSendMultiple;

    public async Task Receive(Intent intent)
    {
        try
        {
            SharedDraft? share = null;

            // The inbox places the share only if the person and the server are still the ones it arrived for.
            var placed = await inbox.Receive(async () =>
            {
                share = await Task.Run(() => Stage(intent));
                return share is { Text.Length: 0, Files.Count: 0 } ? null : share;
            });

            if (share is { Text.Length: 0, Files.Count: 0, Total: > 0 })
            {
                toasts.Show(ShareWords.NothingReadable, ToastKind.Error);
                return;
            }

            if (placed)
            {
                navigation.Open(Addresses.Share);
            }
        }
        catch (Exception exception)
            when (exception is Java.Lang.Exception or IOException or UnauthorizedAccessException)
        {
            logger.LogWarning(exception, "DroverHand could not take what another app shared");
        }
    }

    #endregion

    #region Private Methods

    private SharedDraft Stage(Intent intent)
    {
        var text = intent.GetStringExtra(Intent.ExtraText)?.Trim() ?? string.Empty;
        var root = new DirectoryInfo(System.IO.Path.Combine(FileSystem.CacheDirectory, Folder));

        if (root.Exists)
        {
            root.Delete(recursive: true);
        }

        root.Create();

        // The largest file the server takes, as the app last read it. No rules read yet means no bound: the copy
        // goes ahead and the server refuses a large one as it always has.
        return ShareStaging.Stage(text, [.. Items(intent)], root, session.MaxFileBytes, logger);
    }

    // Android puts the shared streams on the intent's clip. Only content addresses are read: a file address could
    // name one of this app's own files, and another app must not be able to have those attached. Anything else is
    // an item that cannot be read, and is counted as one.
    private IEnumerable<ShareItem> Items(Intent intent)
    {
        var resolver = AndroidApplication.Context.ContentResolver!;

        for (var index = 0; index < (intent.ClipData?.ItemCount ?? 0); index++)
        {
            if (intent.ClipData!.GetItemAt(index)?.Uri is { Scheme: ContentResolver.SchemeContent } address)
            {
                yield return new ShareItem(() => Open(resolver, address));
            }
            else
            {
                yield return new ShareItem(() => throw new IOException("A shared item is not a content address."));
            }
        }
    }

    private static ShareItemContent Open(ContentResolver resolver, AndroidUri address)
    {
        try
        {
            using var cursor = resolver.Query(
                address,
                [global::Android.Provider.IOpenableColumns.DisplayName],
                null,
                null,
                null);
            var name = cursor is not null && cursor.MoveToFirst() && !cursor.IsNull(0) ? cursor.GetString(0) : null;

            return new ShareItemContent(
                name ?? string.Empty,
                resolver.OpenInputStream(address) ?? throw new IOException("Android did not open a shared file."));
        }
        catch (Exception exception) when (exception is Java.Lang.Exception or UnauthorizedAccessException)
        {
            // The platform's own failure is said as one the staging knows: this item alone is left out.
            throw new IOException("Android could not read a shared item.", exception);
        }
    }

    #endregion
}
