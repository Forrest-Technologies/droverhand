namespace Drover.Native.Controls;

/// <summary>One full-width option. The text is the accessible name and the mark keeps its room when selected.</summary>
internal sealed class ChoiceRow : PlainButton
{
    #region Private Fields

    private readonly Icon mark = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly bool multiple;

    private bool selected;

    #endregion

    #region Constructors

    public ChoiceRow(string label, bool multiple)
    {
        this.multiple = multiple;
        var words = Styles.Text(label, "DvTextLabel");
        words.TextWrapping = TextWrapping.Wrap;
        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        Grid.SetColumn(words, 1);
        content.Children.Add(mark);
        content.Children.Add(words);
        Content = content;
        HorizontalAlignment = HorizontalAlignment.Stretch;
        HorizontalContentAlignment = HorizontalAlignment.Stretch;
        Padding = Tokens.Space("DvSpace3", "DvSpace2");
        RingInside = true;
        AutomationProperties.SetName(this, label);
        AutomationProperties.SetAccessibilityView(mark, AccessibilityView.Raw);
        AutomationProperties.SetAccessibilityView(words, AccessibilityView.Raw);
        ArrowKeyZone.SetIsItem(this, true);
        Loaded += (_, _) => MinHeight = Targets.Minimum;
        Click += (_, _) => Chosen?.Invoke();
        SetMark();
    }

    #endregion

    #region Properties

    public event Action? Chosen;

    public bool Selected
    {
        get => selected;
        set
        {
            if (selected == value)
            {
                return;
            }

            var prior = selected;
            selected = value;
            SetMark();
            if (FrameworkElementAutomationPeer.FromElement(this) is RowPeer peer)
            {
                peer.RaisePropertyChangedEvent(TogglePatternIdentifiers.ToggleStateProperty, StateOf(prior), StateOf(value));
            }
        }
    }

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RowPeer(this);

    protected override void OnKeyDown(KeyRoutedEventArgs args)
    {
        if (args.Key is not VirtualKey.Space)
        {
            base.OnKeyDown(args);
            return;
        }

        args.Handled = true;
        if (IsEnabled && !args.KeyStatus.WasKeyDown)
        {
            Chosen?.Invoke();
        }
    }

    private void SetMark()
    {
        mark.NameOfIcon = (multiple, selected) switch
        {
            (true, true) => IconName.BoxOn,
            (true, false) => IconName.Box,
            (false, true) => IconName.RadioOn,
            _ => IconName.Radio,
        };
        AutomationProperties.SetItemStatus(this, selected ? "Selected" : string.Empty);
    }

    private static ToggleState StateOf(bool value) => value ? ToggleState.On : ToggleState.Off;

    private sealed class RowPeer(ChoiceRow owner) : ButtonAutomationPeer(owner), IToggleProvider
    {
        #region Properties

        public ToggleState ToggleState => StateOf(owner.Selected);

        #endregion

        #region Interface Implementations

        public void Toggle() => ((IInvokeProvider)this).Invoke();

        #endregion

        #region Private Methods

        protected override AutomationControlType GetAutomationControlTypeCore() =>
            owner.multiple ? AutomationControlType.CheckBox : AutomationControlType.RadioButton;

        protected override object? GetPatternCore(PatternInterface patternInterface) =>
            patternInterface is PatternInterface.Toggle ? this : base.GetPatternCore(patternInterface);

        #endregion
    }

    #endregion
}
