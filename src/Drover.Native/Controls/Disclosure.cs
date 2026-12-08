namespace Drover.Native.Controls;

/// <summary>
/// A section that opens and closes, on a faceted frame. While it is closed, one line says what it is set to, inside
/// the control that opens it, so the line is read out with the title.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Body))]
public sealed class Disclosure : Grid
{
    #region Private Fields

    private readonly Facet? frame;

    private readonly CardFrame? cardFrame;

    private readonly DisclosureButton toggle;

    private readonly TextBlock title;

    private readonly ContentPresenter status = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock summary = Styles.Text(null, "DvTextCaption");

    private readonly Icon mark = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly ContentPresenter body = new();

    #endregion

    #region Constructors

    public Disclosure() : this(null)
    {
    }

    internal Disclosure(CardFrame? cardFrame)
    {
        this.cardFrame = cardFrame;
        title = cardFrame is null ? Styles.Text(null) : CardFrame.Heading();
        AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level2);

        var titleRow = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        titleRow.Children.Add(title);
        titleRow.Children.Add(status);
        var words = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        words.Children.Add(titleRow);
        words.Children.Add(summary);

        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace3") };
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(mark, 1);
        content.Children.Add(words);
        content.Children.Add(mark);

        toggle = new(this) { HoverFill = "DvBg2", RingInside = true, Radius = null, Content = content };
        toggle.MinHeight = Targets.Minimum;
        toggle.HorizontalAlignment = HorizontalAlignment.Stretch;
        toggle.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        toggle.Click += (_, _) => Open = !Open;

        if (cardFrame is null)
        {
            frame = new Facet();
            frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
            frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
            SetRow(body, 1);
            frame.Children.Add(toggle);
            frame.Children.Add(body);
            Children.Add(frame);
        }
        else
        {
            cardFrame.UseDisclosureHeader(toggle);
            cardFrame.Body.Content = body;
            Children.Add(cardFrame);
        }

        Show();
        this.WhenShownOrRethemed(Show);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty TitleProperty = Dp.Register<Disclosure, string>(nameof(Title), string.Empty, section => section.Show());

    public static readonly DependencyProperty SummaryProperty = Dp.Register<Disclosure, string?>(nameof(Summary), null, section => section.Show());

    public static readonly DependencyProperty StatusProperty = Dp.Register<Disclosure, object?>(nameof(Status), null, section => section.Show());

    public static readonly DependencyProperty EdgeProperty = Dp.Register<Disclosure, string?>(nameof(Edge), null, section => section.Show());

    public static readonly DependencyProperty RunningProperty =
        Dp.Register<Disclosure, bool>(nameof(Running), false, section => section.Show());

    public static readonly DependencyProperty OpenProperty =
        Dp.Register<Disclosure, bool>(nameof(Open), false, section => section.ShowOpenState());

    public static readonly DependencyProperty BodyProperty = Dp.Register<Disclosure, object?>(nameof(Body), null, section => section.Show());

    public static readonly DependencyProperty TitleWeightProperty =
        Dp.Register<Disclosure, string>(nameof(TitleWeight), "DvWeightHeading", section => section.Show());

    public static readonly DependencyProperty SummaryWrapsProperty = Dp.Register<Disclosure, bool>(nameof(SummaryWraps), true, section => section.Show());

    public static readonly DependencyProperty SummaryLinesProperty =
        Dp.Register<Disclosure, int>(nameof(SummaryLines), 0, section => section.Show());

    public static readonly DependencyProperty InsetProperty = Dp.Register<Disclosure, string>(nameof(Inset), "DvSpace4", section => section.Show());

    /// <summary>What the section holds, in a word or two.</summary>
    public string Title
    {
        get => (string)GetValue(TitleProperty);
        set => SetValue(TitleProperty, value);
    }

    /// <summary>One line that says what the section is set to, shown while it is closed.</summary>
    public string? Summary
    {
        get => (string?)GetValue(SummaryProperty);
        set => SetValue(SummaryProperty, value);
    }

    /// <summary>What the thing the section is about is doing now, in words, shown after the title: a badge, usually.</summary>
    public object? Status
    {
        get => GetValue(StatusProperty);
        set => SetValue(StatusProperty, value);
    }

    /// <summary>A color token for the frame's edge, for a section that marks a state on its edge. The usual edge when null.</summary>
    public string? Edge
    {
        get => (string?)GetValue(EdgeProperty);
        set => SetValue(EdgeProperty, value);
    }

    /// <summary>True while a tool the section is about runs: its frame's edge lies still in the theme's own color.</summary>
    public bool Running
    {
        get => (bool)GetValue(RunningProperty);
        set => SetValue(RunningProperty, value);
    }

    // The edge's color when nothing marks it.
    private string Resting => Open ? "DvEdge" : "DvLine";

    /// <summary>Whether the section is open. It can be bound both ways.</summary>
    public bool Open
    {
        get => (bool)GetValue(OpenProperty);
        set => SetValue(OpenProperty, value);
    }

    /// <summary>What the section holds. It is in the screen only while the section is open.</summary>
    public object? Body
    {
        get => GetValue(BodyProperty);
        set => SetValue(BodyProperty, value);
    }

    /// <summary>The weight of the title, as a token name. A card in a conversation is lighter than a section of a form.</summary>
    public string TitleWeight
    {
        get => (string)GetValue(TitleWeightProperty);
        set => SetValue(TitleWeightProperty, value);
    }

    /// <summary>False keeps the summary to one line, cut short with an ellipsis, as a card's line of arguments is.</summary>
    public bool SummaryWraps
    {
        get => (bool)GetValue(SummaryWrapsProperty);
        set => SetValue(SummaryWrapsProperty, value);
    }

    /// <summary>The number of summary lines shown while closed, or zero for all of them.</summary>
    public int SummaryLines
    {
        get => (int)GetValue(SummaryLinesProperty);
        set => SetValue(SummaryLinesProperty, value);
    }

    /// <summary>The space between the frame's sides and what is in it, as a token name. A card set inside another keeps less on a phone.</summary>
    public string Inset
    {
        get => (string)GetValue(InsetProperty);
        set => SetValue(InsetProperty, value);
    }

    #endregion

    #region Public Methods

    /// <summary>Puts the focus on the control that opens the section.</summary>
    public void TakeFocus() => toggle.TakeFocus();

    /// <summary>
    /// Marks the edge with a color for a moment, then lets it settle back to the edge at rest: how a tool ended, seen as
    /// it happens. Any later change to the section draws the edge at rest at once.
    /// </summary>
    public void Settle(string colorKey)
    {
        if (frame is null)
        {
            return;
        }

        var brush = new SolidColorBrush(Tokens.Color(this, colorKey));
        frame.Edge = brush;
        Motion.Settle(brush, Tokens.Color(this, Resting));
    }

    #endregion

    #region Private Methods

    private void Show()
    {
        title.Text = Title;
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[TitleWeight];
        summary.TextWrapping = SummaryWraps ? TextWrapping.Wrap : TextWrapping.NoWrap;
        summary.TextTrimming = SummaryWraps && SummaryLines == 0 ? TextTrimming.None : TextTrimming.CharacterEllipsis;
        summary.MaxLines = SummaryLines;
        status.Content = Status;
        summary.Text = Summary ?? string.Empty;
        summary.Visibility = !Open && Summary is not null ? Visibility.Visible : Visibility.Collapsed;
        mark.NameOfIcon = Open ? IconName.ChevronDown : IconName.ChevronRight;
        mark.Foreground = Tokens.Brush(this, "DvText3");
        body.Content = Open ? Body : null;
        body.Visibility = Open ? Visibility.Visible : Visibility.Collapsed;
        var edge = Running ? "DvEmber" : Edge ?? Resting;
        if (frame is not null)
        {
            toggle.Padding = Tokens.Space(Inset, "DvSpace3");
            body.Padding = new(Tokens.Number(Inset), Tokens.Number("DvSpace2"), Tokens.Number(Inset), Tokens.Number("DvSpace5"));
            frame.Role = FacetRole.Frame;
            frame.Edge = Tokens.Brush(this, edge);
        }
        else if (cardFrame is not null)
        {
            toggle.Padding = new(0);
            cardFrame.Body.Visibility = body.Visibility;
            cardFrame.SetInset(Inset);
            cardFrame.SetEdge(edge);
        }

        AutomationProperties.SetName(toggle, !Open && Summary is not null ? $"{Title}, {Summary}" : Title);
    }

    private void ShowOpenState()
    {
        Show();
        (FrameworkElementAutomationPeer.FromElement(toggle) as DisclosureButtonPeer)?.TellOpenChanged();
    }

    #endregion

    #region Nested Types

    private sealed class DisclosureButton(Disclosure owner) : PlainButton
    {
        protected override AutomationPeer OnCreateAutomationPeer() => new DisclosureButtonPeer(this, owner);
    }

    private sealed class DisclosureButtonPeer(DisclosureButton button, Disclosure owner)
        : ButtonAutomationPeer(button), IExpandCollapseProvider
    {
        #region Properties

        public ExpandCollapseState ExpandCollapseState =>
            owner.Open ? ExpandCollapseState.Expanded : ExpandCollapseState.Collapsed;

        #endregion

        #region Interface Implementations

        public void Expand() => owner.Open = true;

        public void Collapse() => owner.Open = false;

        #endregion

        #region Public Methods

        public void TellOpenChanged() => RaisePropertyChangedEvent(
            ExpandCollapsePatternIdentifiers.ExpandCollapseStateProperty,
            owner.Open ? ExpandCollapseState.Collapsed : ExpandCollapseState.Expanded,
            ExpandCollapseState);

        #endregion

        #region Private Methods

        protected override object? GetPatternCore(PatternInterface patternInterface) =>
            patternInterface is PatternInterface.ExpandCollapse ? this : base.GetPatternCore(patternInterface);

        #endregion
    }

    #endregion
}
