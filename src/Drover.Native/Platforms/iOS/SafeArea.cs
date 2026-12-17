namespace Drover.Native.Platform;

/// <summary>Keeps a full-window grid's children inside the iOS visible bounds, and above the soft keyboard when asked.</summary>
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
                Windows.UI.ViewManagement.InputPaneVisibilityEventArgs args)
            {
                ApplyPadding();
                // The shell and any open sheet each need padding, but only one should scroll the focused form.
                // Letting Uno move the root viewport as well would push the conversation header offscreen.
                if (sender.Visible && !args.EnsuredFocusedElementInView)
                {
                    grid.DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
                    {
                        if (sender.Visible && grid.XamlRoot is { } root && FocusManager.GetFocusedElement(root) is UIElement editor)
                        {
                            editor.StartBringIntoView(new() { AnimationDesired = false });
                        }
                    });
                }

                args.EnsuredFocusedElementInView = true;
            }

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
                    // VisibleBounds may already end above the keyboard; take the larger inset so a foldable phone's
                    // composer and Send stay above the keys instead of under them or shifting mid-tap.
                    bottom = Math.Max(bottom, keyboardHeight);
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
