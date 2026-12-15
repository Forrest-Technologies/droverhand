namespace Drover.Native.Controls;

/// <summary>
/// A button that opens a short list of actions. The list is the platform's own flyout: it closes on Escape and on
/// a press outside it, and puts the focus back on the button. The arrow keys, Home, and End move between the
/// actions, and the first one that can be taken has the focus when the list opens.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Items))]
public sealed class Menu : Grid
{
    #region Private Fields

    private readonly PlainButton trigger = new() { Fill = "DvBg2", Line = "DvLine" };

    private readonly Icon icon = new() { Size = 20 };

    private readonly TextBlock words = new();

    private readonly StackPanel list = new();

    private readonly Flyout flyout = new() { Placement = FlyoutPlacementMode.BottomEdgeAlignedLeft };

    private readonly SwipeDismiss swipe;

    private MenuItem? afterClose;

    private FrameworkElement? opener;

    private bool listDirty = true;

    #endregion

    #region Constructors

    public Menu()
    {
        HorizontalAlignment = HorizontalAlignment.Left;
        var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number("DvSpace2") };
        content.Children.Add(icon);
        content.Children.Add(words);
        trigger.Content = content;
        trigger.Padding = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), 0);
        trigger.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        trigger.Click += (_, _) => OpenAt(trigger);
        Children.Add(trigger);

        list.Background = Tokens.Transparent;
        swipe = new SwipeDismiss(list, list, Close);
        flyout.Content = list;
        flyout.Opened += (_, _) => FirstFocus()?.TakeFocus();
        flyout.Closed += (_, _) =>
        {
            if (afterClose is { } item)
            {
                afterClose = null;
                DispatcherQueue.TryEnqueue(() => Act(item));
            }
        };
        list.KeyDown += (_, key) => Move(key);
        Items.CollectionChanged += (_, _) => MarkListDirty();
        Describe();
        this.WhenShownOrRethemed(Rethemed);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty LabelProperty = Dp.Register<Menu, string>(nameof(Label), string.Empty, menu => menu.Describe());

    public static readonly DependencyProperty AccessibleLabelProperty =
        Dp.Register<Menu, string?>(nameof(AccessibleLabel), null, menu => menu.Describe());

    public static readonly DependencyProperty TriggerIconProperty =
        Dp.Register<Menu, IconName?>(nameof(TriggerIcon), null, menu => menu.Describe());

    public static readonly DependencyProperty ShowTriggerLabelProperty =
        Dp.Register<Menu, bool>(nameof(ShowTriggerLabel), true, menu => menu.ShapeTrigger());

    public static readonly DependencyProperty HeaderProperty =
        Dp.Register<Menu, UIElement?>(nameof(Header), null, menu => menu.MarkListDirty());

    public string Label
    {
        get => (string)GetValue(LabelProperty);
        set => SetValue(LabelProperty, value);
    }

    /// <summary>A fuller name for the button when its label alone is ambiguous. It starts with the label.</summary>
    public string? AccessibleLabel
    {
        get => (string?)GetValue(AccessibleLabelProperty);
        set => SetValue(AccessibleLabelProperty, value);
    }

    public IconName? TriggerIcon
    {
        get => (IconName?)GetValue(TriggerIconProperty);
        set => SetValue(TriggerIconProperty, value);
    }

    public bool ShowTriggerLabel
    {
        get => (bool)GetValue(ShowTriggerLabelProperty);
        set => SetValue(ShowTriggerLabelProperty, value);
    }

    /// <summary>
    /// What stands at the top of the flyout, above the actions, with a line under it: the reaction bar. Without one the
    /// menu is unchanged.
    /// </summary>
    public UIElement? Header
    {
        get => (UIElement?)GetValue(HeaderProperty);
        set => SetValue(HeaderProperty, value);
    }

    /// <summary>The actions, in the order shown.</summary>
    public System.Collections.ObjectModel.ObservableCollection<MenuItem> Items { get; } = [];

    /// <summary>The menu's button, for a layout that shapes it: the dock of a phone stacks its icon over its label.</summary>
    public PlainButton Trigger => trigger;

    internal bool InDock { get; set; }

    /// <summary>Where the list opens relative to its trigger.</summary>
    public FlyoutPlacementMode Placement
    {
        get => flyout.Placement;
        set => flyout.Placement = value;
    }

    #endregion

    #region Public Methods

    internal void ConstrainLabel(double width)
    {
        words.TextTrimming = TextTrimming.CharacterEllipsis;
        words.MaxWidth = Math.Max(0, width - trigger.Padding.Left - trigger.Padding.Right - 2 * Tokens.Number("DvBorder"));
    }

    /// <summary>Puts the focus on the menu's button: where it belongs after something the menu opened has closed.</summary>
    public void ReturnFocusToTrigger() => trigger.TakeFocus();

    /// <summary>Closes the list and puts the focus back where it was opened from.</summary>
    public void Close()
    {
        if (!flyout.IsOpen)
        {
            return;
        }

        flyout.Hide();
        DispatcherQueue.TryEnqueue(FocusOpener);
    }

    #endregion

    #region Internal Methods

    /// <summary>Opens the actions from a control that has its own layout and accessible name.</summary>
    internal void OpenAt(Pressable anchor)
    {
        opener = anchor;
        SyncList();
        StyleList(anchor);
        flyout.ShowAt(anchor);
    }

    /// <summary>True while the list is open.</summary>
    public bool IsOpen => flyout.IsOpen;

    /// <summary>
    /// Opens the list where a right-click or a long press landed, in <paramref name="anchor"/>'s space, or at the
    /// menu's button when there is no place (the keyboard). Closing it puts the focus back where it was opened from.
    /// </summary>
    public void OpenAtPoint(FrameworkElement anchor, Windows.Foundation.Point? place)
    {
        if (flyout.IsOpen)
        {
            return;
        }

        opener = anchor;
        SyncList();

        if (place is not { } point)
        {
            StyleList(anchor);
            flyout.ShowAt(trigger);
            return;
        }

        StyleList(anchor);
        flyout.ShowAt(anchor, new Microsoft.UI.Xaml.Controls.Primitives.FlyoutShowOptions { Position = point });
    }

    private void StyleList(FrameworkElement source)
    {
        var presenter = new Style(typeof(FlyoutPresenter));
        presenter.Setters.Add(new Setter(Control.BackgroundProperty, Tokens.Brush(source, "DvBg2")));
        // A list that floats over the page has no shadow to lift it, so its line is the control edge, not the quiet one.
        presenter.Setters.Add(new Setter(Control.BorderBrushProperty, Tokens.Brush(source, "DvEdge")));
        presenter.Setters.Add(new Setter(Control.BorderThicknessProperty, new Thickness(Tokens.Number("DvBorder"))));
        presenter.Setters.Add(new Setter(Control.CornerRadiusProperty, new CornerRadius(Tokens.Number("DvRadiusCard"))));
        presenter.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(Tokens.Number("DvSpace1"))));
        presenter.Setters.Add(new Setter(MinWidthProperty, Tokens.Number("DvMenuWidth")));
        presenter.Setters.Add(new Setter(MinHeightProperty, 0d));
        presenter.Setters.Add(new Setter(Control.IsTabStopProperty, false));
        flyout.FlyoutPresenterStyle = presenter;
        list.RequestedTheme = source.ActualTheme;
    }

    #endregion

    #region Private Methods

    private void ShapeTrigger()
    {
        var inset = ShowTriggerLabel ? Tokens.Number("DvSpace3") : 0;
        trigger.Padding = new(inset, 0, inset, 0);
        trigger.MinWidth = ShowTriggerLabel ? 0 : Targets.Minimum;
        Describe();
    }

    private void Describe()
    {
        icon.Visibility = TriggerIcon is null ? Visibility.Collapsed : Visibility.Visible;
        icon.NameOfIcon = TriggerIcon ?? IconName.More;
        icon.Foreground = trigger.CurrentInk;
        words.Text = Label;
        words.Visibility = ShowTriggerLabel ? Visibility.Visible : Visibility.Collapsed;

        // A button that is only a mark sits bare among the other marks beside it; one with words is a quiet button.
        (trigger.Fill, trigger.Line) = ShowTriggerLabel && !InDock ? ("DvBg2", "DvLine") : (null, null);
        AutomationProperties.SetName(trigger, AccessibleLabel ?? Label);
        AutomationProperties.SetName(list, Label);
    }

    private void Rethemed()
    {
        Describe();
        if (Header is not null)
        {
            MarkListDirty();
        }
    }

    private void MarkListDirty()
    {
        listDirty = true;
        if (flyout.IsOpen)
        {
            SyncList();
        }
    }

    private void SyncList()
    {
        if (!listDirty)
        {
            return;
        }

        listDirty = false;
        list.Children.Clear();

        if (Header is { } header)
        {
            if (header is ReactionBar bar)
            {
                bar.MoveDown = FocusFirstOpen;
            }

            list.Children.Add(header);
            list.Children.Add(new Border
            {
                Height = Tokens.Number("DvBorder"),
                Background = Tokens.Brush(this, "DvLine"),
                Margin = new(0, Tokens.Number("DvSpace1"), 0, Tokens.Number("DvSpace1")),
            });
        }

        foreach (var item in Items)
        {
            item.Click -= Choose;
            item.Click += Choose;
            list.Children.Add(item);
        }
    }

    // The menu closes and the focus goes back to its button first, so a dialog the action opens remembers the
    // button as the place to return to.
    private void Choose(object sender, RoutedEventArgs args)
    {
        if (swipe.Dragging)
        {
            return;
        }

        var item = (MenuItem)sender;
        if (item.OpensFlyout)
        {
            afterClose = item;
            flyout.Hide();
            return;
        }

        flyout.Hide();
        Act(item);
    }

    private void Act(MenuItem item)
    {
        FocusOpener();
        item.RaiseSelected();
    }

    private MenuItem? FirstOpen() => Items.FirstOrDefault(item => item.IsEnabled);

    private Pressable? FirstFocus() => Header is ReactionBar bar ? bar.FirstItem() : FirstOpen();

    private void FocusFirstOpen() => FirstOpen()?.TakeFocus();

    private void FocusOpener()
    {
        if (opener is Pressable pressable)
        {
            pressable.TakeFocus();
            return;
        }

        if (opener is Control control)
        {
            control.Focus(FocusState.Programmatic);
        }
    }

    private void Move(KeyRoutedEventArgs key)
    {
        MenuItem[] open = [.. Items.Where(item => item.IsEnabled)];
        var index = Array.FindIndex(open, item => item.FocusState is not FocusState.Unfocused);

        if (key.Key is VirtualKey.Up && index == 0 && Header is ReactionBar bar)
        {
            key.Handled = true;
            bar.FirstItem()?.TakeFocus();
            return;
        }

        var target = key.Key switch
        {
            _ when open.Length == 0 => null,
            VirtualKey.Down => open[(index + 1) % open.Length],
            VirtualKey.Up => open[(index - 1 + open.Length) % open.Length],
            VirtualKey.Home => open[0],
            VirtualKey.End => open[^1],
            _ => null,
        };

        if (target is not null)
        {
            key.Handled = true;
            target.TakeFocus();
        }
    }

    #endregion
}
