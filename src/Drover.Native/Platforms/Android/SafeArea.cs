namespace Drover.Native.Droid;

/// <summary>Keeps a full-window grid's children inside Uno's Android visible bounds.</summary>
internal static class SafeArea
{
    #region Private Fields

    private static event Action<Android.Views.WindowInsets?>? RefreshRequested;

    #endregion

    #region Public Methods

    internal static void Refresh() => RefreshRequested?.Invoke(null);


    public static void Attach(Grid grid, bool avoidKeyboard = false)
    {
        grid.Loaded += (_, _) =>
        {
            if (Application.Current is not App { MainWindow: { } window })
            {
                return;
            }

            var view = Windows.UI.ViewManagement.ApplicationView.GetForCurrentView();
            var legacyKeyboardInsets = !OperatingSystem.IsAndroidVersionAtLeast(30);
            var keyboard = avoidKeyboard && (legacyKeyboardInsets || OperatingSystem.IsAndroidVersionAtLeast(37))
                ? Windows.UI.ViewManagement.InputPane.GetForCurrentView()
                : null;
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

            void RefreshInsets(Android.Views.WindowInsets? insets)
            {
                ApplyPadding(insets);
                if (insets is null)
                {
                    grid.InvalidateMeasure();
                    grid.InvalidateArrange();
                }
            }

            void VisibleBoundsChanged(Windows.UI.ViewManagement.ApplicationView sender, object args) => ApplyPadding();

            void SizeChanged(object sender, WindowSizeChangedEventArgs args) => ApplyPadding();

            void KeyboardChanged(
                Windows.UI.ViewManagement.InputPane sender,
                Windows.UI.ViewManagement.InputPaneVisibilityEventArgs args)
            {
                if (!legacyKeyboardInsets)
                {
                    // SafeArea already avoids the IME. Uno's automatic viewport would move the root again.
                    args.EnsuredFocusedElementInView = true;
                    if (sender.Visible)
                    {
                        grid.DispatcherQueue.TryEnqueue(
                            Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => RevealFocusedEditor(grid));
                    }

                    return;
                }

                ApplyPadding();
                // Hiding can be raised before the window has committed its new insets.
                grid.DispatcherQueue.TryEnqueue(() => ApplyPadding());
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

            void ApplyPadding(Android.Views.WindowInsets? insets = null)
            {
                var bounds = window.Bounds;
                var visible = view.VisibleBounds;
                if (visible.Width > 0 && visible.Height > 0)
                {
                    var bottom = Math.Max(0, bounds.Bottom - visible.Bottom);
                    var keyboardHeight = legacyKeyboardInsets ? keyboard?.OccludedRect.Height ?? 0 : 0;
                    bottom = BottomInset(bottom, keyboardHeight, avoidKeyboard, insets);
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

    private static void RevealFocusedEditor(Grid grid)
    {
        if (grid.XamlRoot is not { } root || FocusManager.GetFocusedElement(root) is not FrameworkElement editor)
        {
            return;
        }

        for (var parent = VisualTreeHelper.GetParent(editor);
             parent is not null;
             parent = VisualTreeHelper.GetParent(parent))
        {
            if (ReferenceEquals(parent, grid))
            {
                editor.StartBringIntoView(new() { AnimationDesired = false });
                return;
            }
        }
    }


    private static double BottomInset(
        double system, double keyboard, bool avoidKeyboard, Android.Views.WindowInsets? dispatchedInsets)
    {
        // Before Android 11 the visible-frame measurement ends above the navigation bar.
        if (!OperatingSystem.IsAndroidVersionAtLeast(30))
        {
            return system + keyboard;
        }

        if (Uno.UI.ContextHelper.Current is MainActivity activity
            && activity.Window?.DecorView is { IsAttachedToWindow: true } decor
            && (dispatchedInsets ?? decor.RootWindowInsets) is { } insets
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

        return system;
    }

    #endregion

    #region Insets Dispatch

    internal sealed class InsetsListener : Java.Lang.Object, Android.Views.View.IOnApplyWindowInsetsListener
    {
        public Android.Views.WindowInsets OnApplyWindowInsets(
            Android.Views.View view, Android.Views.WindowInsets insets)
        {
            // Recents can restore the IME after the activity has resumed, without changing the window size.
            RefreshRequested?.Invoke(insets);
            return view.OnApplyWindowInsets(insets) ?? insets;
        }
    }

    #endregion
}
