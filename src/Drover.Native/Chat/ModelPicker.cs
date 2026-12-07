namespace Drover.Native.Chat;

/// <summary>
/// The model picker, opened from the conversation's footer for the conversation and from the bot editor for the bot.
/// It sits in the screen as an element with no size of its own, so that a phone has a window to rise from. On a wide
/// window it is a flyout anchored to the control that opened it, on the panel surface with the card's corners. Under
/// the width where a sheet comes from below, it is that sheet. What it draws is <see cref="ModelPickerView"/>, and
/// what it holds is the view model it was given.
/// </summary>
internal sealed class ModelPicker : Grid
{
    #region Private Fields

    private readonly Flyout flyout = new();

    private readonly Sheet sheet = new();

    private Control? anchor;

    private ModelPickerView? view;

    private bool inFlyout;

    #endregion

    #region Constructors

    public ModelPicker()
    {
        Children.Add(sheet);
        sheet.Closed += () => Dismiss(keyboard: true);
        flyout.Closed += (_, _) => Dismiss(view?.UsedKeyboard is true);
    }

    #endregion

    #region Properties

    /// <summary>The picker closed, however it was closed.</summary>
    public event Action? Closed;

    /// <summary>True while the picker is showing.</summary>
    public bool IsOpen => view is not null;

    #endregion

    #region Public Methods

    /// <summary>
    /// Whether the footer offers the picker: the conversation can be written to, and the models are known or could not
    /// be read, in which case the picker is how to try again. Where nothing is known yet there is no button. A search
    /// that finds nothing is the picker's own state and does not take the button away behind it.
    /// </summary>
    public static bool Offers(ComposerViewModel composer) =>
        composer is { Disabled: false, Picker.State: ModelPickerState.Ready or ModelPickerState.NoMatch or ModelPickerState.Failed };

    /// <summary>
    /// Opens the picker over <paramref name="model"/>. <paramref name="title"/> names it on a phone, and
    /// <paramref name="placement"/> is the edge of the opener a flyout comes out of.
    /// </summary>
    public void Open(Control opener, ModelPickerViewModel model, string title, FlyoutPlacementMode placement)
    {
        if (view is not null || opener.XamlRoot is not { } root)
        {
            return;
        }

        anchor = opener;
        model.Open();
        inFlyout = root.Size.Width >= (double)Styles.Dictionary["DvBreakSheet"];
        view = new(model, wide: inFlyout) { RequestedTheme = opener.ActualTheme };
        view.CloseRequested += Close;

        if (inFlyout)
        {
            var gutter = Tokens.Number("DvSpace4");
            view.Width = Math.Max(0, Math.Min(Tokens.Number("DvPickerWidth"), root.Size.Width - (2 * gutter)));
            view.ListHeight = Math.Min(Tokens.Number("DvPickerHeight"), root.Size.Height / 2);
            flyout.Placement = placement;
            flyout.FlyoutPresenterStyle = Presenter(opener, root.Size);
            flyout.Content = view;
            flyout.ShowAt(opener);
            return;
        }

        // The sheet holds the picker under its own header and inside its padding, and the picker takes what is left.
        var chrome = (4 * Tokens.Number("DvSpace4")) + Targets.Minimum + Tokens.Number("DvBorder") + Tokens.Number("DvSpace7");
        view.Height = Math.Max(0, root.Size.Height - chrome);
        sheet.Title = title;
        sheet.Body = view;
        sheet.Open = true;
    }

    /// <summary>Closes the picker, and the focus goes back to the control that opened it.</summary>
    public void Close()
    {
        if (view is null)
        {
            return;
        }

        if (inFlyout)
        {
            flyout.Hide();
        }
        else
        {
            var keyboard = view.UsedKeyboard;
            sheet.Open = false;
            Dismiss(keyboard);
        }
    }

    #endregion

    #region Private Methods

    private void Dismiss(bool keyboard)
    {
        if (view is null)
        {
            return;
        }

        view = null;
        if (inFlyout)
        {
            anchor?.Focus(keyboard ? FocusState.Keyboard : FocusState.Programmatic);
        }

        anchor = null;
        Closed?.Invoke();
    }

    // The flyout is the panel surface with a line and the card's corners, and no padding of its own: the rail and the
    // options meet its edges.
    private static Style Presenter(FrameworkElement scope, Size window)
    {
        var presenter = new Style(typeof(FlyoutPresenter));
        presenter.Setters.Add(new Setter(Control.BackgroundProperty, Tokens.Brush(scope, "DvBg2")));
        presenter.Setters.Add(new Setter(Control.BorderBrushProperty, Tokens.Brush(scope, "DvLine")));
        presenter.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(Tokens.Number("DvBorder"))));
        presenter.Setters.Add(new Setter(Control.CornerRadiusProperty, new CornerRadius(Tokens.Number("DvRadiusCard"))));
        presenter.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(0)));
        presenter.Setters.Add(new Setter(Control.IsTabStopProperty, false));
        presenter.Setters.Add(new Setter(FrameworkElement.MinWidthProperty, 0d));
        presenter.Setters.Add(new Setter(FrameworkElement.MaxWidthProperty, window.Width));
        presenter.Setters.Add(new Setter(FrameworkElement.MaxHeightProperty, window.Height));
        return presenter;
    }

    #endregion
}
