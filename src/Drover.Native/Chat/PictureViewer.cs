namespace Drover.Native.Chat;

/// <summary>
/// A compact picture inspector that any conversation surface can host. The caller supplies an already-authorized
/// picture; pinch, scroll, double tap, buttons, and keyboard commands only change its local view.
/// </summary>
internal sealed class PictureViewer : Grid
{
    #region Private Fields

    private const float MaxZoom = 4;

    private readonly Dialog dialog;

    private readonly StackPanel body = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly FlowPanel tools = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly ScrollViewer viewport = new()
    {
        HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollMode = ScrollMode.Enabled,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        VerticalScrollMode = ScrollMode.Enabled,
        ZoomMode = ZoomMode.Enabled,
        MinZoomFactor = 1,
        MaxZoomFactor = MaxZoom,
        IsTabStop = true,
    };

    private readonly Image picture = new() { Stretch = Stretch.Uniform };

    private readonly Button zoomOut = new() { Content = "\u2212" };

    private readonly TextBlock zoomLevel = Styles.Text("100%", "DvTextCaption");

    private readonly Button zoomIn = new() { Content = "+" };

    private readonly Button fit = new() { Content = "Fit" };

    private readonly Button fileAction = new() { Visibility = Visibility.Collapsed };

    private readonly StatusNote status = new();

    private int pictureWidth;

    private int pictureHeight;

    private Func<Task>? actOnFile;

    #endregion

    #region Constructors

    public PictureViewer()
    {
        viewport.Content = picture;
        viewport.Background = Tokens.Brush(this, "DvBg0");
        viewport.PreviewKeyDown += Pressed;
        viewport.DoubleTapped += (_, args) => ZoomAt(
            viewport.ZoomFactor <= 1.01f ? 2 : 1,
            args.GetPosition(viewport));
        viewport.ViewChanged += (_, _) => ShowZoom();
        AutomationProperties.SetHelpText(viewport, "Pinch, scroll, or use the arrow and plus or minus keys to inspect the picture.");

        zoomOut.MinWidth = zoomOut.MinHeight = Targets.Minimum;
        zoomIn.MinWidth = zoomIn.MinHeight = Targets.Minimum;
        fit.MinHeight = Targets.Minimum;
        AutomationProperties.SetName(zoomOut, "Zoom out");
        AutomationProperties.SetName(zoomIn, "Zoom in");
        AutomationProperties.SetName(fit, "Fit picture");
        zoomOut.Click += (_, _) => StepZoom(inward: false);
        zoomIn.Click += (_, _) => StepZoom(inward: true);
        fit.Click += (_, _) => Fit();
        zoomLevel.VerticalAlignment = VerticalAlignment.Center;
        zoomLevel.TextAlignment = TextAlignment.Center;
        zoomLevel.MinWidth = Targets.Minimum;
        AutomationProperties.SetLiveSetting(zoomLevel, AutomationLiveSetting.Polite);

        tools.Children.Add(zoomOut);
        tools.Children.Add(zoomLevel);
        tools.Children.Add(zoomIn);
        tools.Children.Add(fit);
        tools.Children.Add(fileAction);
        fileAction.MinHeight = Targets.Minimum;
        fileAction.Click += async (_, _) =>
        {
            if (actOnFile is { } action)
            {
                await action();
            }
        };
        body.Children.Add(viewport);
        body.Children.Add(status);
        body.Children.Add(tools);

        dialog = new() { Body = body, InitialFocus = viewport, Compact = true };
        dialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => Changed());
        Children.Add(dialog);
        Unloaded += (_, _) => Close();
    }

    #endregion

    #region Properties

    public bool IsOpen => dialog.Open;

    #endregion

    #region Public Methods

    /// <summary>Opens this host's picture dialog. This host must be in the same visual tree as its caller.</summary>
    public void Open(
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap source,
        string name,
        int width = 0,
        int height = 0,
        string? actionName = null,
        Func<Task>? action = null,
        string? actionLabel = null) =>
        Open(source, name, width, height, problem: null, actionName, action, actionLabel);

    /// <summary>Opens while a picture is still arriving, then <see cref="Update"/> replaces its state in place.</summary>
    public void Open(
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? source,
        string name,
        int width,
        int height,
        string? problem,
        string? actionName = null,
        Func<Task>? action = null,
        string? actionLabel = null)
    {
        if (XamlRoot is not { } root)
        {
            return;
        }

        actOnFile = action;
        fileAction.Content = actionLabel ?? actionName ?? string.Empty;
        fileAction.Visibility = actionName is null || action is null ? Visibility.Collapsed : Visibility.Visible;
        AutomationProperties.SetName(fileAction, actionName ?? string.Empty);
        dialog.Title = name;
        AutomationProperties.SetName(picture, name);
        AutomationProperties.SetName(viewport, $"Inspect {name}");
        SetPicture(source, width, height, problem);
        root.Changed -= Resized;
        root.Changed += Resized;
        Place(root.Size);
        dialog.Open = true;
        Fit();
    }

    public void Update(
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? source,
        int width,
        int height,
        string? problem)
    {
        var changedSize = SetPicture(source, width, height, problem);
        if (changedSize && dialog.Open && XamlRoot is { } root)
        {
            Place(root.Size);
        }
    }

    public void ShowActionStatus(string? text, NoteKind kind)
    {
        if (picture.Source is not null)
        {
            status.Kind = kind;
            status.Text = text;
        }
    }

    public void Close() => dialog.Open = false;

    #endregion

    #region Private Methods

    private void Changed()
    {
        if (dialog.Open)
        {
            return;
        }

        if (XamlRoot is { } root)
        {
            root.Changed -= Resized;
        }

        picture.Source = null;
        pictureWidth = pictureHeight = 0;
        actOnFile = null;
        fileAction.Visibility = Visibility.Collapsed;
        status.Text = null;
        Fit();
    }

    private void Resized(XamlRoot root, XamlRootChangedEventArgs args) => Place(root.Size);

    private bool SetPicture(
        Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap? source,
        int width,
        int height,
        string? problem)
    {
        var shownWidth = width > 0 ? width : source?.PixelWidth ?? (int)Tokens.Number("DvImageWidth");
        var shownHeight = height > 0
            ? height
            : source?.PixelHeight ?? (int)Math.Round(Tokens.Number("DvImageWidth") / Tokens.Number("DvImageRatio"));
        var changedSize = !ReferenceEquals(picture.Source, source)
            || pictureWidth != shownWidth
            || pictureHeight != shownHeight;
        picture.Source = source;
        picture.Visibility = viewport.Visibility = source is null ? Visibility.Collapsed : Visibility.Visible;
        pictureWidth = shownWidth;
        pictureHeight = shownHeight;
        status.Kind = problem is null ? NoteKind.Info : NoteKind.Danger;
        status.Text = source is not null ? null : problem ?? "Loading picture.";
        return changedSize;
    }

    private void Place(Size room)
    {
        if (pictureWidth <= 0 || pictureHeight <= 0)
        {
            return;
        }

        var edge = Tokens.Number("DvSpace6");
        var padding = Tokens.Number("DvSpace4");
        // Two toolbar rows reserve enough room even when a narrow dialog wraps the file action below the zoom controls.
        var toolbar = (2 * Targets.Minimum) + (2 * Tokens.Number("DvSpace2"));
        var header = Targets.Minimum + (2 * padding);
        var widest = Math.Max(1, room.Width - edge - (2 * padding) - (2 * Tokens.Number("DvBorder")));
        var tallest = Math.Max(1, room.Height - edge - header - toolbar - (2 * padding));
        var scale = Math.Min(1, Math.Min(widest / pictureWidth, tallest / pictureHeight));
        var width = Math.Max(1, Math.Round(pictureWidth * scale));
        var height = Math.Max(1, Math.Round(pictureHeight * scale));
        picture.Width = viewport.Width = width;
        picture.Height = viewport.Height = height;
        var toolsWidth = (4 * Targets.Minimum) + (3 * Tokens.Number("DvSpace2"));
        dialog.BodyWidth = Math.Max(width, toolsWidth);
        Fit();
    }

    private void Fit()
    {
        viewport.ChangeView(0, 0, 1, disableAnimation: true);
        ShowZoom();
    }

    private void StepZoom(bool inward)
    {
        var scale = viewport.ZoomFactor;
        var next = inward
            ? ScreenZoom.Steps.FirstOrDefault(step => step > scale + 0.01, MaxZoom)
            : ScreenZoom.Steps.LastOrDefault(step => step < scale - 0.01, 1);
        ZoomAt(next, new(viewport.ViewportWidth / 2, viewport.ViewportHeight / 2));
    }

    private void ZoomAt(double scale, Point point)
    {
        var before = Math.Max(1, viewport.ZoomFactor);
        var next = (float)Math.Clamp(scale, 1, MaxZoom);
        var horizontal = ((viewport.HorizontalOffset + point.X) * next / before) - point.X;
        var vertical = ((viewport.VerticalOffset + point.Y) * next / before) - point.Y;
        viewport.ChangeView(horizontal, vertical, next, disableAnimation: Motion.IsReduced);
    }

    private void Pressed(object sender, KeyRoutedEventArgs key)
    {
        var far = IsDown(VirtualKey.Shift);
        var step = far ? 0.8 : 0.25;
        var horizontal = viewport.HorizontalOffset;
        var vertical = viewport.VerticalOffset;
        var handled = true;

        switch (key.Key)
        {
            case VirtualKey.Add or (VirtualKey)187:
                StepZoom(inward: true);
                break;
            case VirtualKey.Subtract or (VirtualKey)189:
                StepZoom(inward: false);
                break;
            case VirtualKey.Number0 or VirtualKey.Home:
                Fit();
                break;
            case VirtualKey.Left:
                horizontal -= viewport.ViewportWidth * step;
                break;
            case VirtualKey.Right:
                horizontal += viewport.ViewportWidth * step;
                break;
            case VirtualKey.Up:
                vertical -= viewport.ViewportHeight * step;
                break;
            case VirtualKey.Down:
                vertical += viewport.ViewportHeight * step;
                break;
            default:
                handled = false;
                break;
        }

        if (!handled)
        {
            return;
        }

        key.Handled = true;
        if (horizontal != viewport.HorizontalOffset || vertical != viewport.VerticalOffset)
        {
            viewport.ChangeView(horizontal, vertical, null, disableAnimation: true);
        }
    }

    private void ShowZoom()
    {
        var percent = Math.Round(viewport.ZoomFactor * 100);
        zoomLevel.Text = string.Create(CultureInfo.InvariantCulture, $"{percent:0}%");
        zoomOut.IsEnabled = viewport.ZoomFactor > 1.01f;
        zoomIn.IsEnabled = viewport.ZoomFactor < MaxZoom - 0.01f;
        fit.IsEnabled = viewport.ZoomFactor > 1.01f;
    }

    private static bool IsDown(VirtualKey key) =>
        Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(key)
            .HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);

    #endregion
}
