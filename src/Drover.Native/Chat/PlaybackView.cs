namespace Drover.Native.Chat;

/// <summary>Plays one shared audio or video file for as long as its dialog is open.</summary>
internal sealed class PlaybackView(DroverApi api, StatusNote status) : ContentControl
{
    #region Private Fields

    private CancellationTokenSource? opening;

    private Windows.Media.Playback.MediaPlayer? player;

    private string? staged;

    private Uno.UI.NativeElementHosting.BrowserHtmlElement? webPlayer;

    private EventHandler<JSObject>? webFailed;

    private EventHandler<JSObject>? webReady;

    #endregion

    #region Public Methods

    public async Task Open(SharedFile file, string extension)
    {
        status.Text = "Loading media.";
        if (OperatingSystem.IsBrowser())
        {
            OpenInBrowser(file);
            return;
        }

        var request = new CancellationTokenSource();
        opening = request;
        string? local = null;
        try
        {
            local = System.IO.Path.Combine(Windows.Storage.ApplicationData.Current.TemporaryFolder.Path,
                $"drover-play-{Guid.NewGuid():N}{extension}");
            await Stage(file, local, request.Token);
            request.Token.ThrowIfCancellationRequested();
            var address = new Uri(local);

            var media = new MediaPlayerElement
            {
                AreTransportControlsEnabled = true,
                AutoPlay = false,
                Height = Tokens.Number("DvImageWidth") / Tokens.Number("DvImageRatio"),
            };
            var playback = new Windows.Media.Playback.MediaPlayer { AutoPlay = false };
            player = playback;
            staged = local;
            local = null;
            AutomationProperties.SetName(media, $"Player for {file.Name}");
            playback.MediaFailed += (_, _) => DispatcherQueue.TryEnqueue(() =>
            {
                if (player == playback)
                {
                    Clear();
                    ShowFailure();
                }
            });
            media.SetMediaPlayer(playback);
            Content = media;
            playback.Source = Windows.Media.Core.MediaSource.CreateFromUri(address);
            status.Text = null;
        }
        catch (OperationCanceledException) when (request.IsCancellationRequested)
        {
            Log.For<PlaybackView>().LogDebug("The conversation media read was cancelled");
        }
        catch (Exception exception) when (Failures.IsReportable(exception)
            || exception is ArgumentException or IOException or InvalidOperationException or NotSupportedException
                or UnauthorizedAccessException or System.Runtime.InteropServices.ExternalException)
        {
            Log.For<PlaybackView>().LogWarning(exception, "A conversation media file could not be played");
            if (opening == request)
            {
                Clear();
                ShowFailure();
            }
        }
        finally
        {
            if (opening == request)
            {
                opening = null;
            }

            request.Dispose();
            Delete(local);
        }
    }

    public void Clear()
    {
        opening?.Cancel();
        opening = null;
        if (player is { } media)
        {
            player = null;
            media.Dispose();
        }

        if (webPlayer is { } embedded)
        {
            embedded.UnregisterHtmlEventHandler("error", webFailed!);
            embedded.UnregisterHtmlEventHandler("loadedmetadata", webReady!);
            embedded.SetHtmlAttribute(("src", string.Empty));
            webPlayer = null;
            webFailed = webReady = null;
            Content = null;
            embedded.Dispose();
        }

        Content = null;
        Height = double.NaN;
        Delete(staged);
        staged = null;
    }

    #endregion

    #region Private Methods

    private void OpenInBrowser(SharedFile file)
    {
#if __WASM__
        if (!Uri.TryCreate(file.Href, UriKind.Absolute, out var address)
            || address.GetLeftPart(UriPartial.Authority) != Browser.Origin)
        {
            ShowFailure();
            return;
        }

        var isVideo = file.ContentType == "video/mp4";
        var media = Uno.UI.NativeElementHosting.BrowserHtmlElement.CreateHtmlElement(isVideo ? "video" : "audio");
        webPlayer = media;
        webReady = (_, _) => status.Text = null;
        webFailed = (_, _) =>
        {
            Clear();
            ShowFailure();
        };
        media.RegisterHtmlEventHandler("error", webFailed);
        media.RegisterHtmlEventHandler("loadedmetadata", webReady);
        media.SetHtmlAttribute(("aria-label", $"Player for {file.Name}"), ("controls", string.Empty),
            ("playsinline", string.Empty), ("preload", "metadata"), ("src", address.AbsoluteUri));
        Height = isVideo ? Tokens.Number("DvImageWidth") / Tokens.Number("DvImageRatio") : Targets.Minimum;
        media.SetCssStyle(("width", "100%"), ("height", "100%"));
        Content = media;
#endif
    }

    private void ShowFailure() => status.Text = "This file could not be played.";

    private async Task Stage(SharedFile file, string path, CancellationToken cancellationToken)
    {
        using var response = await api.OpenConversationFile(file.Href, cancellationToken);
        await using var source = await response.Content.ReadAsStreamAsync(cancellationToken);
        await using var target = File.Open(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        await source.CopyToAsync(target, cancellationToken);
    }

    private static void Delete(string? path)
    {
        if (path is null)
        {
            return;
        }

        try
        {
            File.Delete(path);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            Log.For<PlaybackView>().LogWarning(exception, "A temporary playback file could not be removed");
        }
    }

    #endregion
}
