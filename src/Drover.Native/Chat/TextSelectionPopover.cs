namespace Drover.Native.Chat;

/// <summary>
/// The complete text of one message in a single native text field. Markdown normally uses one selectable control per
/// block, which means a phone cannot drag one selection through several paragraphs. This surface keeps the original
/// text together, selects it when opened, and leaves the platform's selection handles and copy command in charge.
/// </summary>
internal sealed class TextSelectionPopover
{
    #region Private Fields

    private readonly IconButton close = new() { Icon = IconName.Close, Label = CloseLabel, Ink = "DvText3" };

    private readonly StackPanel content = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly Flyout flyout = new() { Placement = FlyoutPlacementMode.BottomEdgeAlignedLeft };

    private readonly TextBox text = new()
    {
        AcceptsReturn = true,
        IsReadOnly = true,
        MaxHeight = Tokens.Number("DvDialogWidth"),
        Padding = Tokens.Space("DvSpace3", "DvSpace2"),
        TextWrapping = TextWrapping.Wrap,
        UseSystemFocusVisuals = true,
    };

    #endregion

    #region Constructors

    public TextSelectionPopover()
    {
        text.Template = Styles.Template("DvTextBoxTemplate");
        ScrollViewer.SetVerticalScrollBarVisibility(text, ScrollBarVisibility.Auto);

        var title = Styles.Text(ChatRows.SelectTextLabel, "DvTextCaption");
        title.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level2);

        var head = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        head.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        head.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(close, 1);
        head.Children.Add(title);
        head.Children.Add(close);

        close.Click += (_, _) => flyout.Hide();
        content.Children.Add(head);
        content.Children.Add(text);
        AutomationProperties.SetName(content, ChatRows.SelectTextLabel);
        flyout.Content = content;
        flyout.Opened += (_, _) => SelectAll();
    }

    #endregion

    #region Public Methods

    public void Open(Control from, string value, string fieldName)
    {
        text.Text = value;
        AutomationProperties.SetName(text, fieldName);

        var presenter = new Style(typeof(FlyoutPresenter));
        presenter.Setters.Add(new Setter(Control.BackgroundProperty, Tokens.Brush(from, "DvBg2")));
        presenter.Setters.Add(new Setter(Control.BorderBrushProperty, Tokens.Brush(from, "DvLine")));
        presenter.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(Tokens.Number("DvBorder"))));
        presenter.Setters.Add(new Setter(Control.CornerRadiusProperty, new CornerRadius(Tokens.Number("DvRadiusCard"))));
        presenter.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(Tokens.Number("DvSpace3"))));
        presenter.Setters.Add(new Setter(FrameworkElement.MinHeightProperty, 0d));
        presenter.Setters.Add(new Setter(Control.IsTabStopProperty, false));
        flyout.FlyoutPresenterStyle = presenter;
        content.RequestedTheme = from.ActualTheme;
        flyout.ShowAt(from);
    }

    #endregion

    #region Private Methods

    private void SelectAll()
    {
        text.Focus(FocusState.Programmatic);
        text.SelectAll();
    }

    #endregion

    #region Fixed Words

    public const string CloseLabel = "Close";

    #endregion
}
