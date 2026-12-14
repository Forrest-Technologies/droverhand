namespace Drover.Native.Controls;

/// <summary>
/// A section that opens and closes, on a faceted frame. While it is closed, one line says what it is set to, inside
/// the control that opens it, so the line is read out with the title. It opens and closes through a <see cref="Fold"/>,
/// and only when a person or its owner says so. Where <see cref="CopyText"/> is set, a copy icon stands in its top
/// right corner, beside the control that opens it and never inside it.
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

    // Only in a frame of its own: a card frame folds its own parts.
    private readonly Fold fold = new();

    // Named from the start: an icon button without a name may not load, even while it is hidden.
    private readonly CopyButton copy = new()
    {
        Label = OutputWords.CopyOutput,
        Ink = "DvText3",
        VerticalAlignment = VerticalAlignment.Top,
        Visibility = Visibility.Collapsed,
    };

    private readonly StackPanel words = new();

    private readonly FlowPanel titleRow = new() { Gap = Tokens.Number("DvSpace2") };

    // The title with its summary after it, then the status, on one line: for a dense section whose summary keeps to
    // one line. The two share one run of text, so a narrow screen cuts the summary short and never the status.
    private readonly Grid line = new() { ColumnSpacing = Tokens.Number("DvSpace2") };

    private bool? onOneLine;

    #endregion

    #region Constructors

    public Disclosure() : this(null)
    {
    }

    internal Disclosure(CardFrame? cardFrame)
    {
        this.cardFrame = cardFrame;
        title = Styles.Text(null);
        AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level2);

        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });

        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace3") };
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(mark, 1);
        content.Children.Add(words);
        content.Children.Add(mark);

        toggle = new(this)
        {
            HoverFill = cardFrame is null ? "DvBg2" : "DvBg3",
            RingInside = true,

            // The frame's own corner, one line in: the fill under the pointer follows the frame and leaves its edge showing.
            Radius = "DvRadiusCard",
            Margin = new(Tokens.Number("DvBorder")),
            Content = content,
        };
        toggle.MinHeight = Targets.Minimum;
        toggle.HorizontalAlignment = HorizontalAlignment.Stretch;
        toggle.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        toggle.Click += (_, _) => Open = !Open;
        copy.Text = () => CopyText?.Invoke() ?? string.Empty;

        var header = new Grid();
        header.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        header.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(copy, 1);
        header.Children.Add(toggle);
        header.Children.Add(copy);

        if (cardFrame is null)
        {
            frame = new Facet();
            frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
            frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
            fold.Child = body;
            fold.Closed += Emptied;
            SetRow(fold, 1);
            frame.Children.Add(header);
            frame.Children.Add(fold);
            Children.Add(frame);
        }
        else
        {
            cardFrame.UseDisclosureHeader(header);
            cardFrame.Body.Content = body;
            cardFrame.DisclosureClosed += Emptied;
            Children.Add(cardFrame);
        }

        Show();
        this.WhenShownOrRethemed(Show);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty TitleProperty = Dp.Register<Disclosure, string>(nameof(Title), string.Empty, section => section.Show());

    public static readonly DependencyProperty AccessibleNameProperty =
        Dp.Register<Disclosure, string?>(nameof(AccessibleName), null, section => section.Show());

    public static readonly DependencyProperty SummaryProperty = Dp.Register<Disclosure, string?>(nameof(Summary), null, section => section.Show());

    public static readonly DependencyProperty StatusProperty = Dp.Register<Disclosure, object?>(nameof(Status), null, section => section.Show());

    public static readonly DependencyProperty EdgeProperty = Dp.Register<Disclosure, string?>(nameof(Edge), null, section => section.Show());

    public static readonly DependencyProperty OpenProperty =
        Dp.Register<Disclosure, bool>(nameof(Open), false, section => section.ShowOpenState());

    public static readonly DependencyProperty BodyProperty = Dp.Register<Disclosure, object?>(nameof(Body), null, section => section.Show());

    public static readonly DependencyProperty TitleWeightProperty =
        Dp.Register<Disclosure, string>(nameof(TitleWeight), "DvWeightHeading", section => section.Show());

    public static readonly DependencyProperty SummaryWrapsProperty = Dp.Register<Disclosure, bool>(nameof(SummaryWraps), true, section => section.Show());

    public static readonly DependencyProperty SummaryLinesProperty =
        Dp.Register<Disclosure, int>(nameof(SummaryLines), 0, section => section.Show());

    public static readonly DependencyProperty InsetProperty = Dp.Register<Disclosure, string>(nameof(Inset), "DvSpace4", section => section.Show());

    public static readonly DependencyProperty DenseProperty = Dp.Register<Disclosure, bool>(nameof(Dense), false, section => section.Show());

    public static readonly DependencyProperty CopyTextProperty =
        Dp.Register<Disclosure, Func<string>?>(nameof(CopyText), null, section => section.Show());

    public static readonly DependencyProperty CopyLabelProperty =
        Dp.Register<Disclosure, string>(nameof(CopyLabel), OutputWords.CopyOutput, section => section.Show());

    /// <summary>What the section holds, in a word or two.</summary>
    public string Title
    {
        get => (string)GetValue(TitleProperty);
        set => SetValue(TitleProperty, value);
    }


    /// <summary>A stable accessible name when it must differ from the compact visible title and summary.</summary>
    public string? AccessibleName

    {
        get => (string?)GetValue(AccessibleNameProperty);
        set => SetValue(AccessibleNameProperty, value);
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

    /// <summary>True for a section in a conversation, which keeps less room above and below its line than a form's does.</summary>
    public bool Dense
    {
        get => (bool)GetValue(DenseProperty);
        set => SetValue(DenseProperty, value);
    }

    /// <summary>What the copy icon in the section's corner copies, read when it is pressed. No icon when null.</summary>
    public Func<string>? CopyText
    {
        get => (Func<string>?)GetValue(CopyTextProperty);
        set => SetValue(CopyTextProperty, value);
    }

    /// <summary>The copy icon's name: "Copy output", "Copy reasoning".</summary>
    public string CopyLabel
    {
        get => (string)GetValue(CopyLabelProperty);
        set => SetValue(CopyLabelProperty, value);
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
        var brush = new SolidColorBrush(Tokens.Color(this, colorKey));
        if (cardFrame is not null)
        {
            cardFrame.SetEdgeBrush(brush);
        }
        else
        {
            frame!.Edge = brush;
        }

        Motion.Settle(brush, Tokens.Color(this, Resting));
    }

    #endregion

    #region Private Methods

    private void Show()
    {
        Lay(Dense && !SummaryWraps);
        ShowTitle();
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[TitleWeight];
        summary.TextWrapping = SummaryWraps ? TextWrapping.Wrap : TextWrapping.NoWrap;
        summary.TextTrimming = SummaryWraps && SummaryLines == 0 ? TextTrimming.None : TextTrimming.CharacterEllipsis;
        summary.MaxLines = SummaryLines;
        status.Content = Status;
        summary.Text = Summary ?? string.Empty;
        summary.Visibility = !Open && Summary is not null && onOneLine is false ? Visibility.Visible : Visibility.Collapsed;
        mark.NameOfIcon = Open ? IconName.ChevronDown : IconName.ChevronRight;
        mark.Foreground = Tokens.Brush(this, "DvText3");
        words.Spacing = Dense ? 0 : Tokens.Number("DvSpace1");
        copy.Label = CopyLabel;
        copy.Visibility = CopyText is null ? Visibility.Collapsed : Visibility.Visible;
        copy.VerticalAlignment = Dense ? VerticalAlignment.Center : VerticalAlignment.Top;
        copy.Margin = Dense ? new(0, 0, Tokens.Number("DvSpace1"), 0) : new(0, Tokens.Number("DvSpace1"), Tokens.Number("DvSpace1"), 0);

        // What it holds stays while it closes, and leaves once nothing of it shows.
        if (Open)
        {
            body.Content = Body;
        }

        var edge = Edge ?? Resting;
        toggle.Padding = Tokens.Space(Inset, Dense ? "DvSpace2" : "DvSpace3");
        if (frame is not null)
        {
            body.Padding = new(Tokens.Number(Inset), Tokens.Number(Dense ? "DvSpace1" : "DvSpace2"), Tokens.Number(Inset), Tokens.Number(Dense ? "DvSpace3" : "DvSpace5"));
            frame.Role = FacetRole.Frame;
            frame.Edge = Tokens.Brush(this, edge);
            fold.Show(Open);
        }
        else
        {
            cardFrame!.ShowDisclosure(Title, Open, Inset, edge);
        }

        AutomationProperties.SetName(toggle, AccessibleName ?? (!Open && Summary is not null ? $"{Title}, {Summary}" : Title));
    }

    // The words of the line: the title and status over the summary, or all three on one line.
    private void Lay(bool oneLine)
    {
        if (onOneLine == oneLine)
        {
            return;
        }

        onOneLine = oneLine;
        titleRow.Children.Clear();
        line.Children.Clear();
        words.Children.Clear();
        title.VerticalAlignment = oneLine ? VerticalAlignment.Center : VerticalAlignment.Top;
        title.TextWrapping = oneLine ? TextWrapping.NoWrap : TextWrapping.Wrap;
        title.TextTrimming = oneLine ? TextTrimming.CharacterEllipsis : TextTrimming.None;
        SetColumn(status, oneLine ? 1 : 0);

        if (oneLine)
        {
            line.Children.Add(title);
            line.Children.Add(status);
            words.Children.Add(line);
        }
        else
        {
            titleRow.Children.Add(title);
            titleRow.Children.Add(status);
            words.Children.Add(titleRow);
            words.Children.Add(summary);
        }
    }

    // On one line the summary follows the title in the caption's size and color, and stays as the section opens, so
    // the line under the pointer never changes height.
    private void ShowTitle()
    {
        if (onOneLine is not true || Summary is not { Length: > 0 } after)
        {
            title.Text = Title;
            return;
        }

        title.Inlines.Clear();
        title.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = Title });
        title.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run
        {
            Text = $"  {after}",
            FontSize = Tokens.Number("DvText12"),
            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightBody"],
            Foreground = Tokens.Brush(this, "DvText3"),
        });
    }

    private void Emptied()
    {
        if (!Open)
        {
            body.Content = null;
        }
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
