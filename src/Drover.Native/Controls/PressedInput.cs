namespace Drover.Native.Controls;

/// <summary>
/// Keeps a text input where it stands while a mouse press gives it the focus. The platform answers new focus by
/// bringing the input into view, and it does so before the press has moved the caret. An input taller than the
/// window then moves under the pointer, so the press lands on a line that was not pressed.
/// </summary>
internal static class PressedInput
{
    #region Private Fields

    // How far a held mouse moves before it is selecting words, which must scroll the page along with it.
    private const double DragDistance = 4;

    #endregion

    #region Public Methods

    /// <summary>
    /// Leaves the page where it is from the moment a mouse press focuses <paramref name="input"/> until the button
    /// is let go, a key is pressed, or the mouse drags. Focus by keyboard or by touch scrolls as before.
    /// </summary>
    public static void StaysWherePressed(this Control input)
    {
        var mouse = false;
        var placing = false;
        Point? pressedAt = null;

        void Done()
        {
            placing = false;
            pressedAt = null;
        }

        input.PointerEntered += (_, pointer) => mouse = pointer.Pointer.PointerDeviceType is not Microsoft.UI.Input.PointerDeviceType.Touch;
        input.GettingFocus += (_, focus) =>
        {
            // The browser focuses the input a second time, as the keyboard would, while the press is still giving it
            // the focus. That second focus is the one that scrolls, so it must not end what the press began.
            if (mouse && focus.FocusState is FocusState.Pointer)
            {
                placing = true;
                pressedAt = null;
            }
        };
        input.AddHandler(
            UIElement.PointerPressedEvent,
            new PointerEventHandler((_, pointer) => pressedAt = placing ? pointer.GetCurrentPoint(null).Position : null),
            handledEventsToo: true);
        input.AddHandler(
            UIElement.PointerMovedEvent,
            new PointerEventHandler((_, pointer) =>
            {
                if (pressedAt is { } start)
                {
                    var now = pointer.GetCurrentPoint(null).Position;
                    if (Math.Abs(now.X - start.X) > DragDistance || Math.Abs(now.Y - start.Y) > DragDistance)
                    {
                        Done();
                    }
                }
            }),
            handledEventsToo: true);
        input.AddHandler(UIElement.PointerReleasedEvent, new PointerEventHandler((_, _) => Done()), handledEventsToo: true);
        input.AddHandler(UIElement.PointerCanceledEvent, new PointerEventHandler((_, _) => Done()), handledEventsToo: true);
        input.AddHandler(UIElement.PointerCaptureLostEvent, new PointerEventHandler((_, _) => Done()), handledEventsToo: true);
        input.AddHandler(UIElement.KeyDownEvent, new KeyEventHandler((_, _) => Done()), handledEventsToo: true);
        input.LostFocus += (_, _) => Done();
        input.BringIntoViewRequested += (_, request) =>
        {
            if (placing)
            {
                request.Handled = true;
            }
        };
    }

    #endregion
}
