namespace Drover.Native.Droid;

/// <summary>Keeps a full-window grid's children inside Uno's Android visible bounds.</summary>
internal static class SafeArea
{
    #region Public Methods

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

            view.VisibleBoundsChanged += VisibleBoundsChanged;
            window.SizeChanged += SizeChanged;
            grid.Unloaded += Detach;
            ApplyPadding();

            void VisibleBoundsChanged(Windows.UI.ViewManagement.ApplicationView sender, object args) => ApplyPadding();

            void SizeChanged(object sender, WindowSizeChangedEventArgs args) => ApplyPadding();

            void KeyboardChanged(
                Windows.UI.ViewManagement.InputPane sender,
                Windows.UI.ViewManagement.InputPaneVisibilityEventArgs args) => ApplyPadding();

            void Detach(object sender, RoutedEventArgs args)
            {
                if (keyboard is not null)
                {
                    keyboard.Showing -= KeyboardChanged;
                    keyboard.Hiding -= KeyboardChanged;
                }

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
                    // Uno's Android 11+ keyboard inset includes the navigation bar. The older visible-frame
                    // measurement ends above that bar, so only that measurement needs the system inset added.
                    bottom = OperatingSystem.IsAndroidVersionAtLeast(30)
                        ? Math.Max(bottom, keyboardHeight)
                        : bottom + keyboardHeight;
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
}
