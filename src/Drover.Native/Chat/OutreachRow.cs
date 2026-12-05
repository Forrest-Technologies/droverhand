namespace Drover.Native.Chat;

/// <summary>
/// The footer inside a message the bot wrote on its own: a small "On its own" label, then two chips, Useful and Less
/// of this. On a message about something still open it also has Not now and Stop reminders. A prepared
/// draft puts the approval and its actions ahead of feedback. After the person puts the message down the chips
/// collapse to one line.
/// </summary>
public sealed class OutreachRow : Grid
{
    #region Private Fields

    private readonly TextBlock label = Styles.Text(null, "DvTextCaption");

    private readonly FlowPanel chips = new()
    {
        Gap = Tokens.Number("DvSpace1"),
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private readonly Chip useful = new(toggles: true);

    private readonly Chip lessOfThis = new(toggles: true);

    private readonly Chip notNow = new(toggles: false);

    private readonly Chip stopReminding = new(toggles: false);

    private readonly TextBlock approvalState = Styles.Text(null, "DvTextLabel");

    private readonly TextBlock approvalArguments = Styles.Text(null, "DvText12");

    private readonly TextBlock approvalProblem = Styles.Text(null, "DvTextSecondary");

    private readonly Button approve = new() { Content = "Approve", Kind = ButtonKind.Primary };

    private readonly Button deny = new() { Content = "Deny" };

    private readonly StackPanel decisions = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly FacetLink reviewApproval = new()
    {
        Content = OutreachCardViewModel.ReviewApprovalLabel,
        Role = AutomationControlType.Button,
        Fill = "DvBg2",
        HoverFill = "DvBg3",
        Edge = "DvEmber",
        HoverEdge = "DvEmber",
        Ink = "DvEmber",
        HoverInk = "DvEmber",
        HorizontalAlignment = HorizontalAlignment.Left,
        Padding = Tokens.Space("DvSpace3", "DvSpace1"),
    };

    private readonly TextBlock caption = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock problem = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock line = Styles.Text(null, "DvTextSecondary");

    private readonly StackPanel stack = new() { Spacing = Tokens.Number("DvSpace1") };

    private OutreachCardViewModel? model;

    #endregion

    #region Constructors

    public OutreachRow()
    {
        label.TextWrapping = caption.TextWrapping = problem.TextWrapping = line.TextWrapping = TextWrapping.Wrap;
        AutomationProperties.SetAutomationId(this, "OutreachRow");
        AutomationProperties.SetAutomationId(label, "OutreachLabel");
        AutomationProperties.SetAutomationId(useful, "OutreachUseful");
        AutomationProperties.SetAutomationId(lessOfThis, "OutreachLessOfThis");
        AutomationProperties.SetAutomationId(notNow, "OutreachNotNow");
        AutomationProperties.SetAutomationId(stopReminding, "OutreachStopReminding");
        AutomationProperties.SetAutomationId(reviewApproval, "OutreachOpenDraft");
        AutomationProperties.SetName(reviewApproval, OutreachCardViewModel.ReviewApprovalLabel);
        AutomationProperties.SetAutomationId(line, "OutreachLine");
        AutomationProperties.SetLiveSetting(problem, AutomationLiveSetting.Polite);
        AutomationProperties.SetLiveSetting(line, AutomationLiveSetting.Polite);

        useful.Click += async (_, _) => await Press(static row => row.Useful());
        lessOfThis.Click += async (_, _) => await Press(static row => row.LessOfThis());
        notNow.Click += async (_, _) => await Press(static row => row.NotNow());
        stopReminding.Click += async (_, _) => await Press(static row => row.StopReminding());

        chips.Children.Add(useful);
        chips.Children.Add(lessOfThis);
        chips.Children.Add(notNow);
        chips.Children.Add(stopReminding);

        approvalArguments.FontFamily = Tokens.FontMono;
        approvalArguments.TextWrapping = approvalProblem.TextWrapping = TextWrapping.Wrap;
        AutomationProperties.SetLiveSetting(approvalState, AutomationLiveSetting.Polite);
        AutomationProperties.SetLiveSetting(approvalProblem, AutomationLiveSetting.Polite);
        approve.Padding = deny.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        approve.Click += async (_, _) => await Press(static row => row.Decide(approved: true));
        deny.Click += async (_, _) => await Press(static row => row.Decide(approved: false));
        decisions.Children.Add(approve);
        decisions.Children.Add(deny);

        stack.Children.Add(label);
        stack.Children.Add(approvalState);
        stack.Children.Add(approvalArguments);
        stack.Children.Add(decisions);
        stack.Children.Add(reviewApproval);
        stack.Children.Add(approvalProblem);
        stack.Children.Add(chips);
        stack.Children.Add(caption);
        stack.Children.Add(problem);
        stack.Children.Add(line);
        var footer = new Border
        {
            Child = stack,
            BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0),
            Padding = new(0, Tokens.Number("DvSpace2"), 0, 0),
        };
        footer.WhenShownOrRethemed(() => footer.BorderBrush = Tokens.Brush(footer, "DvLine"));
        Children.Add(footer);
        Visibility = Visibility.Collapsed;

        Loaded += (_, _) =>
        {
            model?.PropertyChanged -= OnChanged;
            model?.PropertyChanged += OnChanged;
            Draw(announce: false);
        };
        Unloaded += (_, _) => model?.PropertyChanged -= OnChanged;
    }

    #endregion

    #region Public Methods

    /// <summary>Shows the row for a message the bot wrote on its own, or nothing when the message is not one.</summary>
    public void Show(OutreachCardViewModel? next)
    {
        model?.PropertyChanged -= OnChanged;

        model = next;

        if (model is null)
        {
            Visibility = Visibility.Collapsed;
            return;
        }

        Visibility = Visibility.Visible;

        if (IsLoaded)
        {
            model.PropertyChanged += OnChanged;
        }

        Draw(announce: false);
    }

    #endregion

    #region Private Methods

    private async Task Press(Func<OutreachCardViewModel, Task> act)
    {
        if (model is null)
        {
            return;
        }

        var pressed = model;
        var list = Place();
        list?.KeepThisPlace();
        try
        {
            await act(pressed);
        }
        finally
        {
            // Unloading during the request can remove the change subscription. The pressed row still draws the
            // answer, even when no further property change is coming.
            if (ReferenceEquals(model, pressed))
            {
                Draw(announce: true);
            }

            DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                UpdateLayout();
                list?.PutBack();
            });
        }
    }

    private void OnChanged(object? sender, PropertyChangedEventArgs change)
    {
        if (model is null || change.PropertyName is not (null or ""))
        {
            return;
        }

        Draw(announce: Place() is not null);
    }

    private void Draw(bool announce)
    {
        if (model is null)
        {
            return;
        }

        label.Text = model.Label;
        chips.Visibility = Shown(model.ShowsChips);
        useful.Show(model.UsefulLabel, model.UsefulName, model.IsUseful, model.ChipsEnabled);
        lessOfThis.Show(model.LessOfThisLabel, model.LessOfThisName, model.IsLessOfThis, model.ChipsEnabled);
        notNow.Show(model.NotNowLabel, model.NotNowName, pressed: false, model.ChipsEnabled);
        stopReminding.Show(model.StopRemindingLabel, model.StopRemindingName, pressed: false, model.ChipsEnabled);
        notNow.Visibility = stopReminding.Visibility = Shown(model.ShowsDismissals);
        approvalState.Text = model.ApprovalState ?? string.Empty;
        approvalState.Visibility = Shown(model.ApprovalState is not null);
        approvalArguments.Text = model.ApprovalArguments ?? string.Empty;
        approvalArguments.Visibility = Shown(model.ApprovalArguments is not null);
        approvalProblem.Text = model.ApprovalProblem ?? string.Empty;
        approvalProblem.Visibility = Shown(model.ApprovalProblem is not null);
        decisions.Visibility = Shown(model.ShowsDecisions);
        approve.IsEnabled = deny.IsEnabled = model.CanDecide;
        reviewApproval.Address = model.DraftAddress;
        reviewApproval.Visibility = Shown(model.ShowsOpenDraft);
        caption.Text = model.Caption ?? string.Empty;
        caption.Visibility = Shown(model.Caption is not null);
        problem.Text = model.Problem ?? string.Empty;
        problem.Visibility = Shown(model.Problem is not null);
        line.Text = model.Line ?? string.Empty;
        line.Visibility = Shown(model.Line is not null);

        if (announce && model.Announcement is not null)
        {
            var host = model.Problem is not null ? problem : line;
            AutomationProperties.SetLiveSetting(host, AutomationLiveSetting.Polite);
            var peer = FrameworkElementAutomationPeer.FromElement(host)
                ?? FrameworkElementAutomationPeer.CreatePeerForElement(host);
            peer?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
            model.Heard();
        }
    }

    private MessageList? Place()
    {
        for (DependencyObject? node = this; node is not null; node = VisualTreeHelper.GetParent(node))
        {
            if (node is MessageList list)
            {
                return list;
            }
        }

        return null;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion

    #region Nested Types

    // One chip: a quiet text action. A chip that records a feeling is a toggle, pressed while it is chosen.
    private sealed class Chip : PlainButton
    {
        #region Private Fields

        private readonly bool toggles;

        private readonly TextBlock words = new()
        {
            FontFamily = Tokens.FontUi,
            FontSize = Tokens.Number("DvText13"),
            TextWrapping = TextWrapping.Wrap,
        };

        #endregion

        #region Constructors

        public Chip(bool toggles)
        {
            this.toggles = toggles;
            Content = words;
            Ink = HoverInk = "DvText2";
            MinWidth = Targets.Minimum;
            RingInside = true;
            Padding = new(Tokens.Number("DvSpace2"), 0, Tokens.Number("DvSpace2"), 0);
        }

        #endregion

        #region Properties

        public bool Pressed { get; private set; }

        /// <summary>True for a chip that records a feeling, which assistive technology hears as a toggle.</summary>
        public bool Toggles => toggles;

        #endregion

        #region Public Methods

        public void Show(string text, string name, bool pressed, bool enabled)
        {
            words.Text = text;
            AutomationProperties.SetName(this, name);
            ToolTipService.SetToolTip(this, name);
            IsEnabled = enabled;
            Pressed = toggles && pressed;
            Fill = Pressed ? "DvBg3" : null;
            Ink = HoverInk = Pressed ? "DvText" : "DvText2";

            if (Frame is not null)
            {
                Paint();
            }

            (FrameworkElementAutomationPeer.FromElement(this) as ChipPeer)?.TellToggled();
        }

        #endregion

        #region Private Methods

        protected override AutomationPeer OnCreateAutomationPeer() => new ChipPeer(this);

        #endregion
    }

    // The chip to assistive technology: a toggle with its state where it stands when it records a feeling, else a button.
    private sealed class ChipPeer(Chip owner) : ButtonAutomationPeer(owner), IToggleProvider
    {
        #region Properties

        public ToggleState ToggleState => owner.Pressed ? ToggleState.On : ToggleState.Off;

        #endregion

        #region Interface Implementations

        public void Toggle() => ((IInvokeProvider)this).Invoke();

        #endregion

        #region Public Methods

        public void TellToggled() =>
            RaisePropertyChangedEvent(TogglePatternIdentifiers.ToggleStateProperty, owner.Pressed ? ToggleState.Off : ToggleState.On, ToggleState);

        #endregion

        #region Private Methods

        protected override object? GetPatternCore(PatternInterface patternInterface) =>
            patternInterface is PatternInterface.Toggle && owner.Toggles ? this : base.GetPatternCore(patternInterface);

        #endregion
    }

    #endregion
}
