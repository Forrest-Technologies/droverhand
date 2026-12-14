namespace Drover.Native.Chat;

/// <summary>
/// The row of chips under a message that has a reaction: one chip for each key it has, in reaction key order, with
/// the key's icon and count. A chip is a toggle named as the count reads, pressed when the person is one of the people
/// counted, and choosing it adds or removes the person's reaction. The row wraps and moves by the arrow keys. Nothing
/// appears or changes with animation: a reaction is state, not a live thing.
/// </summary>
public sealed class ReactionChips : Grid
{
    #region Private Fields

    private readonly ArrowKeyZone zone = new() { Label = ChatRows.ReactionsLabel };

    private readonly FlowPanel flow = new()
    {
        Gap = Tokens.Number("DvSpace1"),
        HorizontalAlignment = HorizontalAlignment.Left,
    };

    private Func<string, Task>? save;

    #endregion

    #region Constructors

    public ReactionChips()
    {
        zone.Items = flow;
        Children.Add(zone);
        HorizontalAlignment = HorizontalAlignment.Left;
    }

    #endregion

    #region Public Methods

    /// <summary>Shows the message's reactions in bar order, or hides the row when it has none.</summary>
    public void Show(ChatMessage message, Func<string, Task>? react)
    {
        save = react;
        var byKey = message.Reactions.ToDictionary(summary => summary.Key);
        List<ReactionSummary> shown = [.. ChatRows.ReactionOrder.Where(byKey.ContainsKey).Select(key => byKey[key])];
        Visibility = shown.Count == 0 ? Visibility.Collapsed : Visibility.Visible;

        if (shown.Count == 0)
        {
            flow.Children.Clear();
            return;
        }

        Keyed.Sync(
            flow,
            shown,
            summary => summary.Key,
            _ => NewChip(),
            (chip, summary) => chip.Show(summary, save));
    }

    #endregion

    #region Private Methods

    private static Chip NewChip()
    {
        var chip = new Chip();
        ArrowKeyZone.SetIsItem(chip, true);
        return chip;
    }

    #endregion

    #region Nested Types

    // One reaction's chip: its icon, its count, and whether the person is one of them.
    private sealed class Chip : PlainButton
    {
        #region Private Fields

        private readonly Icon icon = new() { Size = 16, VerticalAlignment = VerticalAlignment.Center };

        private readonly TextBlock number = Styles.Text(null, "DvTextCaption");

        private string? key;

        private Func<string, Task>? react;

        #endregion

        #region Constructors

        public Chip()
        {
            var content = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = Tokens.Number("DvSpace1"),
                VerticalAlignment = VerticalAlignment.Center,
            };
            content.Children.Add(icon);
            content.Children.Add(number);
            Content = content;
            Fill = "DvBg2";
            HoverFill = "DvBg3";
            Line = "DvLine";
            Ink = "DvText2";
            Radius = "DvRadiusControl";
            RingInside = true;
            MinWidth = MinHeight = Targets.Minimum;
            Padding = new(Tokens.Number("DvSpace2"), 0, Tokens.Number("DvSpace2"), 0);
            Click += async (_, _) =>
            {
                if (key is { } chosen && react is { } toggle)
                {
                    await toggle(chosen);
                }
            };
        }

        #endregion

        #region Properties

        public bool Pressed { get; private set; }

        #endregion

        #region Public Methods

        public void Show(ReactionSummary summary, Func<string, Task>? toggle)
        {
            (key, react) = (summary.Key, toggle);
            icon.NameOfIcon = ReactionBar.IconOf(summary.Key);
            number.Text = summary.Count.ToString("N0", CultureInfo.InvariantCulture);
            var name = ChatRows.ChipName(summary);
            AutomationProperties.SetName(this, name);
            AutomationProperties.SetAutomationId(this, $"ReactionChip-{summary.Key}");
            ToolTipService.SetToolTip(this, name);
            IsEnabled = toggle is not null;
            SetPressed(summary.Mine);
        }

        #endregion

        #region Private Methods

        protected override AutomationPeer OnCreateAutomationPeer() => new ChipPeer(this);

        protected override void Paint()
        {
            base.Paint();
            icon.Foreground = Pressed ? Tokens.Brush(this, "DvEmber") : CurrentInk;
            number.Foreground = CurrentInk;
        }

        private void SetPressed(bool pressed)
        {
            Pressed = pressed;
            Fill = pressed ? "DvBg3" : "DvBg2";

            if (Frame is not null)
            {
                Paint();
            }

            (FrameworkElementAutomationPeer.FromElement(this) as ChipPeer)?.TellToggled();
        }

        #endregion
    }

    // The chip to assistive technology: a toggle with its state where it stands.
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
            patternInterface is PatternInterface.Toggle ? this : base.GetPatternCore(patternInterface);

        #endregion
    }

    #endregion
}
