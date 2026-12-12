namespace Drover.Native.Chat;

/// <summary>
/// One file in a conversation. A picture is shown with its dimensions set; a text file shows its first lines, and all
/// of it on "Show all"; anything else is a card. Every form has the same way to get the file. A bot HTML file is shown
/// only in the browser's contained preview surface. A native head that cannot enforce that boundary keeps Download.
/// </summary>
public sealed class FileCard : Grid
{
    #region Private Fields

    private const int MaxPictureAttempts = 2;

    private static readonly SemaphoreSlim pictureReadSlots = new(NativeFilePreview.MaxPicturesPerUser);

    private readonly FileCardViewModel model;

    private readonly Batch batch;

    private readonly DroverApi api;

    private readonly CardFrame card = new(bare: false, fileTitle: true);

    private readonly PlainButton picture = new() { HoverFill = null, Radius = null, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly Border pictureFrame = new();

    private readonly Grid pictureBody = new();

    private readonly Image image = new() { Stretch = Stretch.Uniform };

    private readonly TextBlock pictureProblem = Styles.Text(FileCardViewModel.PictureFailed, "DvTextSecondary");

    private readonly OutputBox preview = new();

    private readonly TextBlock cut = Styles.Text(null, "DvTextSecondary");

    private readonly Button showAll = new() { HorizontalAlignment = HorizontalAlignment.Left };

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly TextBlock inlineName = Styles.Text(null);

    private readonly TextBlock facts = Styles.Text(null, "DvTextCaption");

    // Save, share, and download are known by their icons; each is named with the file it acts on, also as its tooltip.
    private readonly IconButton save = new() { Icon = IconName.Download, Label = FileCardViewModel.Save };

    private readonly IconButton share = new() { Icon = IconName.Share, Label = FileCardViewModel.Share };

    private readonly OpensFile download = new() { HoverFill = null, Radius = null, VerticalAlignment = VerticalAlignment.Center };

    private readonly StatusNote exported = new();

    private readonly Button openPreview = new() { Content = FileCardViewModel.PreviewFile, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly StatusNote previewProblem = new() { Kind = NoteKind.Danger };

    private readonly HtmlPreview previewSurface = new();

    private readonly Dialog previewDialog = new();

    private readonly Dialog mediaDialog = new();

    private readonly Image viewedPicture = new() { Stretch = Stretch.Uniform };

    private readonly StatusNote mediaStatus = new();

    private readonly StatusNote mediaExportStatus = new();

    private readonly Button keepMedia = new();

    private readonly Button playMedia = new() { Content = "Play", HorizontalAlignment = HorizontalAlignment.Left };

    private readonly PlaybackView playback;

    private readonly NativeFilePreviewControl nativePreview;

    private readonly TextBlock caption = Styles.Text(null, "DvTextSecondary");

    private Guid? loadedPicture;

    private Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? pictureSource;

    private bool pictureFailed;

    private int pictureGeneration;

    private double room = double.NaN;

    #endregion

    #region Constructors

    public FileCard()
        : this(Pieces.Make<FileCardViewModel>())
    {
    }

    /// <summary>A card with a view model made elsewhere, for the gallery, whose samples have no server behind them.</summary>
    internal FileCard(FileCardViewModel model, DroverApi? reads = null)
    {
        this.model = model;
        api = reads ?? ((App)Application.Current).Services.GetRequiredService<DroverApi>();
        nativePreview = new(api);
        playback = new(api, mediaStatus);
        batch = new(this, Apply, Draw);

        // A file takes the width its content needs, up to the width of a picture and the room it is given, as the
        // web client's file does; it never takes its width from where it happens to sit.
        card.MaxWidth = Tokens.Number("DvImageWidth");
        card.HorizontalAlignment = HorizontalAlignment.Left;

        pictureProblem.HorizontalAlignment = HorizontalAlignment.Center;
        pictureProblem.VerticalAlignment = VerticalAlignment.Center;
        pictureProblem.TextAlignment = TextAlignment.Center;
        pictureProblem.TextWrapping = TextWrapping.Wrap;
        pictureProblem.Margin = Tokens.Space("DvSpace3", "DvSpace3");
        pictureBody.Children.Add(image);
        pictureBody.Children.Add(pictureProblem);
        pictureFrame.Child = pictureBody;
        pictureFrame.BorderThickness = new(Tokens.Number("DvBorder"));
        pictureFrame.HorizontalAlignment = HorizontalAlignment.Left;
        // Keep even a tiny image at its natural size within a full pointer target.
        picture.MinWidth = Targets.Minimum;
        picture.Content = pictureFrame;
        picture.Padding = new(0);
        picture.Click += (_, _) =>
        {
            if (pictureFailed)
            {
                ReadPictureAgain();
            }
            else
            {
                OpenMedia();
            }
        };

        showAll.Click += async (_, _) => await model.ShowAll();
        save.Click += async (_, _) => await model.Export(save: true);
        share.Click += async (_, _) => await model.Export(save: false);

        var downloadMark = new Icon { NameOfIcon = IconName.Download, Size = 20, VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center };
        download.Content = downloadMark;
        download.Padding = new(0);
        download.Width = download.Height = Targets.Minimum;
        download.RegisterPropertyChangedCallback(Control.ForegroundProperty, (_, _) => downloadMark.Foreground = download.Foreground);
        download.Click += async (_, _) => await KeepFile();

        if (OperatingSystem.IsBrowser())
        {
            openPreview.Click += async (_, _) => await model.Preview();
        }

        previewDialog.Body = previewSurface;
        previewDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, async (_, _) =>
        {
            if (!previewDialog.Open && model.PreviewAddress is not null)
            {
                previewSurface.Clear();
                await model.ClosePreview();
            }
        });

        playMedia.Click += (_, _) => OpenMedia();
        keepMedia.Click += async (_, _) => await KeepFile();
        var media = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        media.Children.Add(viewedPicture);
        media.Children.Add(playback);
        media.Children.Add(mediaStatus);
        media.Children.Add(mediaExportStatus);
        mediaDialog.Body = media;
        mediaDialog.Actions = keepMedia;
        mediaDialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!mediaDialog.Open)
            {
                ResetMedia();
            }
        });

        var body = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        body.Children.Add(picture);
        body.Children.Add(preview);
        body.Children.Add(cut);
        inlineName.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        inlineName.MaxLines = 1;
        inlineName.TextWrapping = TextWrapping.NoWrap;
        inlineName.TextTrimming = TextTrimming.CharacterEllipsis;
        body.Children.Add(inlineName);
        body.Children.Add(facts);
        body.Children.Add(caption);
        card.Body.Content = body;

        card.Actions.Children.Add(showAll);
        card.Actions.Children.Add(save);
        card.Actions.Children.Add(share);
        card.Actions.Children.Add(download);
        card.Actions.Children.Add(openPreview);
        card.Actions.Children.Add(playMedia);
        FlowPanel.SetFullRow(nativePreview, true);
        card.Actions.Children.Add(nativePreview);

        card.UseNotes(problem, exported, previewProblem);
        Children.Add(card);
        Children.Add(previewDialog);
        Children.Add(mediaDialog);

        Unloaded += async (_, _) =>
        {
            mediaDialog.Open = false;
            ClearPicture();
            previewSurface.Clear();
            await model.ClosePreview();
        };

        // Nothing shows until the file is drawn, so a card never appears empty with its buttons over each other.
        Visibility = Visibility.Collapsed;
        model.PropertyChanged += (_, _) => batch.Draw();
        this.WhenShownOrRethemed(batch.Draw);
        if (OperatingSystem.IsBrowser())
        {
            // Uno can leave the download link at the top of the card, over the picture, when the
            // body settles. Reposition the link once the actions have moved below the body.
            card.Body.SizeChanged += (_, _) => DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                if (card.IsLoaded && download.Visibility is Visibility.Visible)
                {
                    SemanticTree.PutBack(card.Actions);
                }
            });
        }

        SizeChanged += (_, _) =>
        {
            if (mediaDialog.Open)
            {
                FitViewedPicture();
            }
        };
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty FileProperty = Dp.Register<FileCard, SharedFile?>(nameof(File), null, card => card.batch.Values());

    public static readonly DependencyProperty ReadWholeProperty =
        Dp.Register<FileCard, Func<SharedFile, Task<FileText>>?>(nameof(ReadWhole), null, card => card.batch.Values());

    /// <summary>The file to show. Required.</summary>
    public SharedFile? File
    {
        get => (SharedFile?)GetValue(FileProperty);
        set => SetValue(FileProperty, value);
    }

    /// <summary>Reads a text file's whole content, up to <see cref="FileWords.MaxShownCharacters"/>. Without it there is no "Show all".</summary>
    public Func<SharedFile, Task<FileText>>? ReadWhole
    {
        get => (Func<SharedFile, Task<FileText>>?)GetValue(ReadWholeProperty);
        set => SetValue(ReadWholeProperty, value);
    }

    #endregion

    #region Private Methods

    private void Apply()
    {
        if (model.File is { } before && before.Id != File?.Id)
        {
            mediaDialog.Open = false;
            previewDialog.Open = false;
            previewSurface.Clear();
            _ = model.ClosePreview();
        }

        if (File is { } file)
        {
            model.File = file;
            model.ReadWhole = ReadWhole;
            model.RequestPreview = selected => api.PreviewConversationFile(selected.Href);
            model.RevokePreview = (selected, grant) => api.RevokeConversationFilePreview(selected.Href, grant);
        }
    }

    private void Draw()
    {
        if (File is null || model.File is null)
        {
            ClearPicture();
            nativePreview.SetFile(null);
            Visibility = Visibility.Collapsed;
            return;
        }

        Visibility = Visibility.Visible;
        nativePreview.SetFile(model.File);
        DrawPicture();
        DrawText();

        var inline = model.Kind is FileKind.Image;
        card.SetInline(inline);
        card.Show(
            model.File.Name,
            inline ? null : model.File.Name,
            null,
            waitsForAnswer: false,
            noteText: null,
            NoteKind.Info);
        card.SetTitleToolTip(model.File.Name);
        inlineName.Text = inline ? model.File.Name : string.Empty;
        inlineName.Visibility = inline ? Visibility.Visible : Visibility.Collapsed;
        if (inline)
        {
            ToolTipService.SetToolTip(inlineName, model.File.Name);
        }
        facts.Text = model.Facts;
        save.Visibility = share.Visibility = model.Delivers ? Visibility.Visible : Visibility.Collapsed;
        download.Visibility = model.Delivers ? Visibility.Collapsed : Visibility.Visible;
        // The pressed button stays enabled: disabling it would take keyboard and screen reader focus away from it. The
        // model ignores a press while it works, and the state is told to assistive technology instead.
        AutomationProperties.SetItemStatus(save, model.ExportingWords ?? string.Empty);
        AutomationProperties.SetItemStatus(share, model.ExportingWords ?? string.Empty);
        save.Label = model.SaveName;
        share.Label = model.ShareName;
        AutomationProperties.SetName(download, model.DownloadName);
        ToolTipService.SetToolTip(download, model.DownloadName);

        exported.Kind = model.ExportFailed ? NoteKind.Danger : model.ExportingNote is null ? NoteKind.Ok : NoteKind.Info;
        exported.Text = model.ExportingNote ?? model.ExportStatus;
        caption.Text = model.Caption ?? string.Empty;
        caption.Visibility = model.Caption is null ? Visibility.Collapsed : Visibility.Visible;

        openPreview.Visibility = OperatingSystem.IsBrowser() && model.CanPreview
            ? Visibility.Visible
            : Visibility.Collapsed;
        openPreview.Content = model.PreviewLabel;
        openPreview.IsEnabled = !model.Previewing;
        AutomationProperties.SetName(openPreview, model.PreviewButtonName);
        previewProblem.Text = model.PreviewProblem;
        playMedia.Visibility = FilePlayback.Extension(model.File.ContentType) is not null
            ? Visibility.Visible
            : Visibility.Collapsed;
        AutomationProperties.SetName(playMedia, $"Play {model.File.Name}");
        DrawMedia();
        ShowPreview();
    }


    private void ShowPreview()
    {
        if (File?.Id != model.File.Id || model.PreviewAddress is not { } address)
        {
            previewDialog.Open = false;
            return;
        }

        previewDialog.Title = $"Preview of {model.File.Name}";
        previewSurface.Show(address, model.File.Name);
        previewDialog.Open = true;
    }

    private void DrawPicture()
    {
        var shown = model.Kind is FileKind.Image;
        picture.Visibility = shown ? Visibility.Visible : Visibility.Collapsed;
        if (!shown)
        {
            ClearPicture();
            return;
        }

        pictureFrame.BorderBrush = Tokens.Brush(this, "DvLine");
        pictureFrame.Background = Tokens.Brush(this, "DvBg2");
        AutomationProperties.SetName(image, model.PictureName);
        KeepPictureShape();

        if (loadedPicture != model.File.Id)
        {
            pictureGeneration++;
            loadedPicture = model.File.Id;
            pictureSource = null;
            pictureFailed = false;
            LoadPicture(model.File, pictureGeneration, attempt: 1);
        }

        image.Source = pictureSource;
        image.Visibility = pictureSource is null ? Visibility.Collapsed : Visibility.Visible;
        pictureProblem.Visibility = pictureFailed ? Visibility.Visible : Visibility.Collapsed;
        if (pictureFailed)
        {
            (pictureFrame.Width, pictureFrame.Height) = (double.NaN, double.NaN);
        }

        var pictureName = pictureFailed ? model.RetryPictureName : $"View {model.PictureName}";
        AutomationProperties.SetName(picture, pictureName);
        AutomationProperties.SetName(pictureFrame, pictureName);
    }

    protected override Size MeasureOverride(Size availableSize)
    {
        room = Math.Min(availableSize.Width, card.MaxWidth);
        KeepPictureShape();
        return base.MeasureOverride(availableSize);
    }

    // The frame has the picture's own shape from the start, so nothing below it moves when the picture arrives.
    private void KeepPictureShape()
    {
        if (pictureFailed || model.File is not { Width: > 0 and var wide, Height: > 0 and var high }
            || double.IsNaN(room) || room <= 0)
        {
            return;
        }

        var (width, height) = PreviewSize(room, wide, high);
        if (double.IsNaN(pictureFrame.Width) || Math.Abs(pictureFrame.Width - width) >= 1 || Math.Abs(pictureFrame.Height - height) >= 1)
        {
            (pictureFrame.Width, pictureFrame.Height) = (width, height);
        }
    }

    // Keep tall screenshots inside the same preview box as landscape pictures. A tap opens the original.
    internal static (double Width, double Height) PreviewSize(double room, int wide, int high)
    {
        var scale = Math.Min(1, Math.Min(room / wide, Tokens.Number("DvImageWidth") / high));
        return (Math.Max(1, Math.Round(wide * scale)), Math.Max(1, Math.Round(high * scale)));
    }

    // The server checks who asks for a file, so the picture is read through the same client every request uses.
    private async void LoadPicture(SharedFile file, int generation, int attempt)
    {
        try
        {
            var result = await ReadPicture(file, generation);
            if (!result.Current)
            {
                return;
            }

            if (result.Retry
                && await RetryPicture(file, generation, attempt))
            {
                return;
            }

            FinishPicture(file, generation, result.Source);
        }
        catch (OperationCanceledException exception)
        {
            Log.For<FileCard>().LogDebug(
                "A picture preview timed out on attempt {Attempt} with {ExceptionType}",
                attempt,
                exception.GetType().Name);
            if (!await RetryPicture(file, generation, attempt))
            {
                FinishPicture(file, generation, source: null);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception)
            || exception is ArgumentException or IOException or InvalidOperationException)
        {
            Log.For<FileCard>().LogWarning(exception, "A picture in the conversation could not be read");
            FinishPicture(file, generation, source: null);
        }
    }

    private async Task<(
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? Source,
        bool Current,
        bool Retry)> ReadPicture(SharedFile file, int generation)
    {
        await pictureReadSlots.WaitAsync();
        try
        {
            if (!IsCurrentPicture(file, generation))
            {
                return (null, Current: false, Retry: false);
            }

            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(12));
            var preview = await api.ReadNativePreview(file.Href, timeout.Token);
            var source = preview is { Refusal: null, Image: { } bytes }
                ? NativeFilePreviewControl.DecodePicture(bytes, timeout.Token)
                : null;
            return (source, Current: true, Retry: preview.Refusal is NativePreviewRefusal.TooComplex);
        }
        finally
        {
            pictureReadSlots.Release();
        }
    }

    private async Task<bool> RetryPicture(SharedFile file, int generation, int attempt)
    {
        if (attempt >= MaxPictureAttempts || !IsCurrentPicture(file, generation))
        {
            return false;
        }

        await Task.Delay(TimeSpan.FromMilliseconds(Tokens.Number("DvDur3")));
        if (IsCurrentPicture(file, generation))
        {
            LoadPicture(file, generation, attempt + 1);
        }

        return true;
    }

    private void FinishPicture(
        SharedFile file,
        int generation,
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? source)
    {
        if (!IsCurrentPicture(file, generation))
        {
            return;
        }

        pictureSource = source;
        pictureFailed = source is null;
        batch.Draw();
    }

    private bool IsCurrentPicture(SharedFile file, int generation) =>
        generation == pictureGeneration && loadedPicture == file.Id && model.File.Id == file.Id;

    private void ClearPicture()
    {
        if (loadedPicture is not null)
        {
            pictureGeneration++;
        }

        loadedPicture = null;
        pictureSource = null;
        pictureFailed = false;
        image.Source = null;
        image.Visibility = Visibility.Collapsed;
        pictureProblem.Visibility = Visibility.Collapsed;
    }

    private void DrawText()
    {
        var shown = model.Kind is FileKind.Text;
        preview.Visibility = shown ? Visibility.Visible : Visibility.Collapsed;
        cut.Visibility = shown && model.CutNote is not null ? Visibility.Visible : Visibility.Collapsed;
        showAll.Visibility = shown && model.CutNote is null && model.CanShowAll ? Visibility.Visible : Visibility.Collapsed;
        problem.Text = shown ? model.Problem : null;
        if (!shown)
        {
            return;
        }

        preview.Label = model.PreviewName;
        preview.Show(model.PreviewText);
        cut.Text = model.CutNote ?? string.Empty;
        showAll.Content = model.ShowAllLabel;
        AutomationProperties.SetName(showAll, model.ShowAllName);

        // The button goes away once the text is in, so focus moves to the text it brought.
        if (model.TakeFocusForText())
        {
            preview.TakeFocus();
        }
    }

    private void OpenMedia()
    {
        if (model.File is not { } file || mediaDialog.Open)
        {
            return;
        }

        mediaDialog.Title = file.Name;
        keepMedia.Content = model.Delivers ? FileCardViewModel.Save : FileCardViewModel.Download;
        AutomationProperties.SetName(keepMedia, model.Delivers ? model.SaveName : model.DownloadName);
        FitViewedPicture();
        mediaDialog.Open = true;
        DrawMedia();

        if (model.Kind is not FileKind.Image && FilePlayback.Extension(file.ContentType) is { } extension)
        {
            _ = playback.Open(file, extension);
        }
    }

    private void DrawMedia()
    {
        if (!mediaDialog.Open)
        {
            return;
        }

        mediaExportStatus.Kind = exported.Kind;
        mediaExportStatus.Text = model.ExportingNote ?? model.ExportStatus;
        if (model.Kind is FileKind.Image)
        {
            viewedPicture.Source = pictureSource;
            viewedPicture.Visibility = pictureSource is null ? Visibility.Collapsed : Visibility.Visible;
            AutomationProperties.SetName(viewedPicture, model.PictureName);
            mediaStatus.Text = pictureSource is not null ? null
                : pictureFailed ? FileCardViewModel.PictureFailed : "Loading picture.";
        }
    }

    // The viewer shows the picture as large as the window allows and never larger than the picture is, so a small one
    // is not blown up and a large one is read whole without scrolling.
    private void FitViewedPicture()
    {
        if (model.Kind is not FileKind.Image || model.File is not { Width: > 0 and var wide, Height: > 0 and var high } || XamlRoot is not { } root)
        {
            mediaDialog.BodyWidth = double.NaN;
            (viewedPicture.Width, viewedPicture.Height) = (double.NaN, double.NaN);
            return;
        }

        var (pad, edge, bar) = (Tokens.Number("DvSpace4"), Tokens.Number("DvSpace6"), Targets.Minimum + (2 * Tokens.Number("DvSpace4")));
        var widest = Math.Max(1, root.Size.Width - edge - (2 * pad) - (2 * Tokens.Number("DvBorder")));
        var tallest = Math.Max(1, root.Size.Height - edge - (2 * bar) - (2 * pad) - Targets.Minimum);
        var scale = Math.Min(1, Math.Min(widest / wide, tallest / high));
        (viewedPicture.Width, viewedPicture.Height) = (Math.Round(wide * scale), Math.Round(high * scale));
        mediaDialog.BodyWidth = viewedPicture.Width;
    }

    // A picture that could not be read is read again when the person asks, from its first attempt.
    private void ReadPictureAgain()
    {
        if (model.File is not { } file)
        {
            return;
        }

        pictureGeneration++;
        (pictureSource, pictureFailed) = (null, false);
        batch.Draw();
        LoadPicture(file, pictureGeneration, attempt: 1);
    }

    private void ResetMedia()
    {
        playback.Clear();
        viewedPicture.Source = null;
        viewedPicture.Visibility = Visibility.Collapsed;
        mediaStatus.Text = null;
        mediaExportStatus.Text = null;
    }

    private Task KeepFile()
    {
        if (model.Delivers)
        {
            return model.Export(save: true);
        }

        if (OperatingSystem.IsBrowser() && model.File is { } file
            && Uri.TryCreate(file.Href, UriKind.Absolute, out var address))
        {
            return Link.Download($"{address.GetLeftPart(UriPartial.Path)}?download=true");
        }

        var note = mediaDialog.Open ? mediaExportStatus : exported;
        note.Kind = NoteKind.Danger;
        note.Text = "Saving files is unavailable on this device.";
        return Task.CompletedTask;
    }

    #endregion

    #region Nested Types

    // The browser downloads the original through a link.
    private sealed class OpensFile : PlainButton
    {
        protected override AutomationPeer OnCreateAutomationPeer() => new RoleButtonPeer(this, AutomationControlType.Hyperlink);
    }

    #endregion
}
