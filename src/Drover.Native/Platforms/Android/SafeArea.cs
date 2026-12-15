namespace Drover.Native.Droid;

/// <summary>Keeps a full-window grid's children inside Uno's Android visible bounds.</summary>
internal static class SafeArea
{
    #region Private Fields

    private static event Action? RefreshRequested;

    #endregion

    #region Public Methods

    internal static void Refresh() => RefreshRequested?.Invoke();


    public static void Attach(Grid grid, bool avoidKeyboard = false)
    {
        grid.Loaded += (_, _) =>
        {
            if (Application.Current is not App { MainWindow: { } window })
            {
                return;
            }

            var view = Windows.UI.ViewManagement.ApplicationView.GetForCurrentView();
            var keyboard = avoidKeyboard ? Windows.UI.ViewManagement.InputPane.GetForCurrentView() : null;
            if (keyboard is not null)
            {
                keyboard.Showing += KeyboardChanged;
                keyboard.Hiding += KeyboardChanged;
            }

            RefreshRequested += RefreshInsets;
            view.VisibleBoundsChanged += VisibleBoundsChanged;
            window.SizeChanged += SizeChanged;
            grid.Unloaded += Detach;
            ApplyPadding();

            void RefreshInsets()
            {
                ApplyPadding();
                grid.InvalidateMeasure();
                grid.InvalidateArrange();
            }

            void VisibleBoundsChanged(Windows.UI.ViewManagement.ApplicationView sender, object args) => ApplyPadding();

            void SizeChanged(object sender, WindowSizeChangedEventArgs args) => ApplyPadding();

            void KeyboardChanged(
                Windows.UI.ViewManagement.InputPane sender,
                Windows.UI.ViewManagement.InputPaneVisibilityEventArgs args)
            {
                ApplyPadding();
                // Hiding can be raised before the window has committed its new insets.
                grid.DispatcherQueue.TryEnqueue(ApplyPadding);
            }

            void Detach(object sender, RoutedEventArgs args)
            {
                if (keyboard is not null)
                {
                    keyboard.Showing -= KeyboardChanged;
                    keyboard.Hiding -= KeyboardChanged;
                }

                RefreshRequested -= RefreshInsets;
                view.VisibleBoundsChanged -= VisibleBoundsChanged;
                window.SizeChanged -= SizeChanged;
                grid.Unloaded -= Detach;
            }

            void ApplyPadding()
            {
                var bounds = window.Bounds;
                var visible = view.VisibleBounds;
                if (visible.Width > 0 && visible.Height > 0)
                {
                    var bottom = Math.Max(0, bounds.Bottom - visible.Bottom);
                    var keyboardHeight = keyboard?.OccludedRect.Height ?? 0;
                    bottom = BottomInset(bottom, keyboardHeight, avoidKeyboard);
                    grid.Padding = new(
                        Math.Max(0, visible.Left - bounds.Left),
                        Math.Max(0, visible.Top - bounds.Top),
                        Math.Max(0, bounds.Right - visible.Right),
                        bottom);
                }
            }
        };
    }

    #endregion

    #region Private Methods

    private static double BottomInset(double system, double keyboard, bool avoidKeyboard)
    {
        // Before Android 11 the visible-frame measurement ends above the navigation bar.
        if (!OperatingSystem.IsAndroidVersionAtLeast(30))
        {
            return system + keyboard;
        }

        // InputPane can retain the last occluded rectangle if the IME closed while another
        // app held focus. The attached window reports the currently visible insets in pixels.
        if (Uno.UI.ContextHelper.Current is MainActivity activity
            && activity.Window?.DecorView is { IsAttachedToWindow: true, RootWindowInsets: { } insets }
            && activity.Resources?.DisplayMetrics?.Density is { } density && density > 0)
        {
            var types = Android.Views.WindowInsets.Type.SystemBars() | Android.Views.WindowInsets.Type.DisplayCutout();
            if (avoidKeyboard)
            {
                types |= Android.Views.WindowInsets.Type.Ime();
            }

            if (insets.GetInsets(types) is { } visible)
            {
                return visible.Bottom / density;
            }
        }

        return Math.Max(system, keyboard);
    }

    #endregion
}
