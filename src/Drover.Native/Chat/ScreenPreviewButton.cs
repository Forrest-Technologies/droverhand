namespace Drover.Native.Chat;

/// <summary>Only an explicit tap requests pixels. A recycled or closed row cancels its request.</summary>
internal sealed class ScreenPreviewButton : Grid
{
    #region Private Fields

    private readonly Button show = new() { Content = "View screenshot", HorizontalAlignment = HorizontalAlignment.Left };
    private readonly PictureViewer viewer = new();
    private CancellationTokenSource? pending;

    #endregion

    #region Constructors

    public ScreenPreviewButton(Guid id, Func<Guid, CancellationToken, Task<byte[]>> read)
    {
        Children.Add(show);
        Children.Add(viewer);
        show.Click += async (_, _) => await Open(id, read);
        Unloaded += (_, _) => pending?.Cancel();
    }

    #endregion

    #region Private Methods

    private async Task Open(Guid id, Func<Guid, CancellationToken, Task<byte[]>> read)
    {
        if (pending is not null)
        {
            return;
        }

        using var request = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        pending = request;
        show.IsEnabled = false;
        show.Content = "Loading screenshot…";
        try
        {
            var bytes = await read(id, request.Token);
            request.Token.ThrowIfCancellationRequested();
            var image = NativeFilePreviewControl.DecodePicture(bytes, request.Token, ConnectorLimits.MaxPictureBytes);
            if (image is null)
            {
                show.Content = "Screenshot unavailable";
                return;
            }

            show.Content = "View screenshot";
            viewer.Open(image, "Screenshot", image.PixelWidth, image.PixelHeight);
        }
        catch (DroverApiException error) when (error.StatusCode == HttpStatusCode.NotFound)
        {
            Log.For<ScreenPreviewButton>().LogDebug("Screenshot preview expired with {Status}", error.StatusCode);
            show.Content = "Screenshot expired";
        }
        catch (Exception error) when (error is OperationCanceledException or HttpRequestException or DroverApiException)
        {
            Log.For<ScreenPreviewButton>().LogDebug("Screenshot request ended with {ErrorType}", error.GetType().Name);
            show.Content = "Retry screenshot";
        }
        finally
        {
            pending = null;
            show.IsEnabled = show.Content is "View screenshot" or "Retry screenshot";
        }
    }

    #endregion
}
