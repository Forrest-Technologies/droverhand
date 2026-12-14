namespace Drover.Native.Controls;

/// <summary>
/// The screen and its notifications. A pending action has space above the screen, and ordinary feedback floats
/// below the header without taking pointer input.
/// </summary>
public sealed class ToastHost : Grid
{
    #region Private Fields

    private const int MessageLines = 3;

    // Keep the slots in the tree. Uno's browser accessibility can leave descendants of a shown-again slot hidden.
    private readonly Grid actionSlot = new();

    private readonly Grid feedbackSlot = new()
    {
        IsHitTestVisible = false,
        VerticalAlignment = VerticalAlignment.Top,
    };

    private ToastHostViewModel? model;

    private long? actionId;

    private long? feedbackId;

    private Control? previousFocus;

    #endregion

    #region Constructors

    public ToastHost(FrameworkElement screen)
    {
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });

        var inset = Tokens.Number("DvSpace3");
        var header = Tokens.Number("DvSpace7") + Tokens.Number("DvSpace4");
        actionSlot.Margin = new(inset, 0, inset, 0);
        feedbackSlot.Margin = new(inset, header, inset, 0);
        actionSlot.MaxWidth = feedbackSlot.MaxWidth = Tokens.Number("DvToastWidth");
        AutomationProperties.SetName(actionSlot, "Notification action");

        // The browser keeps descendants relative to their nearest accessible container as the action row moves the page.
        var page = new Grid();
        AutomationProperties.SetName(page, "Current screen");
        page.Children.Add(screen);
        SetRow(page, 1);
        SetRow(feedbackSlot, 1);
        Children.Add(page);
        Children.Add(actionSlot);
        Children.Add(feedbackSlot);

        actionSlot.GettingFocus += (_, args) =>
        {
            if (args.OldFocusedElement is Control control && !InsideAction(control))
            {
                previousFocus = control;
            }
        };
        actionSlot.LostFocus += (_, _) => Refresh();
    }

    #endregion

    #region Properties

    /// <summary>The toasts to show. The shell sets it once.</summary>
    public ToastHostViewModel? Model
    {
        get => model;
        set
        {
            model?.Changed -= Refresh;
            model = value;
            model?.Changed += Refresh;
            Show();
        }
    }

    #endregion

    #region Private Methods

    // The toast service speaks from whatever thread its work ended on.
    private void Refresh() => DispatcherQueue.TryEnqueue(Show);

    private void Show()
    {
        var toasts = model?.Toasts ?? [];
        var focused = XamlRoot is { } root && InsideAction(FocusManager.GetFocusedElement(root) as DependencyObject);
        var actions = toasts.Where(toast => toast.Action is not null);
        var held = focused ? actions.FirstOrDefault(toast => toast.Id == actionId) : null;
        var action = held ?? actions.MinBy(toast => toast.Action!.Until ?? DateTimeOffset.MaxValue);
        var feedback = toasts.LastOrDefault(toast => toast.Action is null);
        var restoreFocus = focused && actionId != action?.Id;
        var actionButton = Draw(actionSlot, action, ref actionId);
        Draw(feedbackSlot, feedback, ref feedbackId);

        if (restoreFocus)
        {
            (actionButton ?? previousFocus)?.Focus(FocusState.Programmatic);
        }

        if (action is null)
        {
            previousFocus = null;
        }
    }

    private PlainButton? Draw(Grid slot, ToastMessage? toast, ref long? shownId)
    {
        if (shownId == toast?.Id)
        {
            return null;
        }

        slot.Children.Clear();
        shownId = toast?.Id;
        if (toast is null)
        {
            return null;
        }

        var tone = toast.Kind switch
        {
            ToastKind.Success => "DvOk",
            ToastKind.Warning => "DvWarn",
            ToastKind.Error => "DvDanger",
            _ => "DvLine",
        };
        var message = Styles.Text(null, "DvTextLabel");
        message.VerticalAlignment = VerticalAlignment.Center;
        message.TextWrapping = TextWrapping.Wrap;
        message.TextTrimming = TextTrimming.CharacterEllipsis;
        message.MaxLines = MessageLines;
        message.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"];
        var kind = ToastHostViewModel.KindWord(toast.Kind);
        Microsoft.UI.Xaml.Documents.Run? status = null;
        if (kind is not null)
        {
            status = new()
            {
                Text = $"{kind} ",
                FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"],
            };
            message.Inlines.Add(status);
        }

        message.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = toast.Message });
        message.Margin = Tokens.Space("DvSpace3", "DvSpace2");
        message.IsHitTestVisible = false;
        AutomationProperties.SetName(message, kind is null ? toast.Message : $"{kind} {toast.Message}");
        AutomationProperties.SetLiveSetting(message, toast.Kind is ToastKind.Error ? AutomationLiveSetting.Assertive : AutomationLiveSetting.Polite);

        // The surface and text have no hit target. Leave the grid background unset so only its buttons can be hit.
        var row = new Grid();
        row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        var surface = new Border
        {
            IsHitTestVisible = false,
            BorderThickness = new(Tokens.Number("DvBorder")),
            CornerRadius = new(Tokens.Number("DvRadiusControl")),
        };
        surface.WhenShownOrRethemed(() =>
        {
            surface.Background = Tokens.Brush(surface, "DvBg2");
            surface.BorderBrush = Tokens.Brush(surface, "DvLine");
            status?.Foreground = Tokens.Brush(surface, tone);
        });
        SetColumnSpan(surface, row.ColumnDefinitions.Count);
        row.Children.Add(surface);
        row.Children.Add(message);

        var act = toast.Action is { } action ? AddActions(row, toast, action) : null;
        slot.Children.Add(row);
        Motion.FadeIn(row);

        var peer = FrameworkElementAutomationPeer.FromElement(message)
            ?? FrameworkElementAutomationPeer.CreatePeerForElement(message);
        peer?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
        return act;
    }

    private PlainButton AddActions(Grid row, ToastMessage toast, ToastAction action)
    {
        var gap = Tokens.Number("DvSpace1");
        row.Margin = new(0, gap, 0, gap);
        var act = new PlainButton
        {
            Content = action.Label,
            FontSize = Tokens.Number("DvText13"),
            Padding = Tokens.Space("DvSpace2", "DvSpace1"),
            VerticalAlignment = VerticalAlignment.Center,
        };
        AutomationProperties.SetName(act, action.Name ?? action.Label);
        act.Click += async (_, _) => await model!.Act(toast);
        var dismiss = new IconButton
        {
            Icon = IconName.Close,
            Label = $"Dismiss: {toast.Message}",
            VerticalAlignment = VerticalAlignment.Center,
        };
        ToolTipService.SetToolTip(dismiss, "Dismiss");
        dismiss.Click += (_, _) => model?.Dismiss(toast);
        SetColumn(act, 1);
        SetColumn(dismiss, 2);
        row.Children.Add(act);
        row.Children.Add(dismiss);
        return act;
    }

    private bool InsideAction(DependencyObject? element)
    {
        for (var node = element; node is not null; node = VisualTreeHelper.GetParent(node))
        {
            if (ReferenceEquals(node, actionSlot))
            {
                return true;
            }
        }

        return false;
    }

    #endregion
}
