namespace Drover.Native.Chat;

/// <summary>
/// One step of a turn's ledger on one line: an icon for the kind of work, its label, the command or path, how long
/// it took, and its state as a small icon (a check when done, a cross when failed, a still mark when stopped), or the
/// word "Running" while it runs, while the ledger's frame takes a still edge in the theme's own color. A failed step says why on a second line.
/// The row is a button: its name says all of it and whether it is open, and opening it shows the call in place, its
/// command or arguments and then what it printed and returned, drawn by what they hold. A group opens to its calls;
/// reasoning opens to its words. It eases open and closed through a <see cref="Fold"/>, and while it is open a copy
/// icon stands at the row's top right, beside the button and never inside it, and copies all of the step. A row that
/// is all of a turn's work (<see cref="Alone"/>) has the icon closed too: no line above it offers a copy.
/// </summary>
internal sealed class LedgerRow : StackPanel
{
    #region Private Fields

    private readonly Grid top = new();

    private readonly Border divider = new();

    // The frame's own corner, one line in: the fill under the pointer follows the frame and leaves its edge showing.
    private readonly PlainButton toggle = new() { HoverFill = "DvBg2", RingInside = true, Radius = "DvRadiusCard", Margin = new(Tokens.Number("DvBorder")) };

    private readonly Icon kind = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock label = Styles.Text(null, "DvTextLabel");

    private readonly TextBlock summary = Styles.Text(null, "DvTextMono");

    private readonly TextBlock failure = Styles.Text(null, "DvTextCaption");

    private readonly TextBlock duration = Styles.Text(null, "DvTextCaption");

    private readonly Icon state = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock statusText = Styles.Text(null, "DvTextCaption");

    private readonly Icon mark = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly Grid line = new() { ColumnSpacing = Tokens.Number("DvSpace2") };

    private readonly FlowPanel metrics = new()
    {
        Gap = Tokens.Number("DvSpace1"),
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly StackPanel body = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly Fold fold = new();

    // Named from the start: an icon button without a name may not load, even while it is hidden.
    private readonly CopyButton copy = new()
    {
        Label = TurnLedger.CopyStep,
        Ink = "DvText3",
        VerticalAlignment = VerticalAlignment.Top,
        Visibility = Visibility.Collapsed,
    };

    private readonly OutputBox liveOutput = new() { Label = ToolCallCardViewModel.OutputTitle, FollowsEnd = true, CopyLabel = OutputWords.CopyOutput };

    private LedgerStep? step;

    private LedgerStep? drawn;

    private ChatEntryParameters? drawnParameters;

    private MarkdownView? reasoningView;

    private Guid? liveCallId;

    private bool open;

    private bool alone;

    // What the person chose by opening or closing the row, or true once they answered the call in it. Until then it is closed.
    private bool? chosen;

    private bool? narrow;

    #endregion

    #region Constructors

    public LedgerRow()
    {
        label.TextTrimming = summary.TextTrimming = TextTrimming.CharacterEllipsis;
        summary.TextWrapping = TextWrapping.NoWrap;
        label.VerticalAlignment = summary.VerticalAlignment = duration.VerticalAlignment = statusText.VerticalAlignment = VerticalAlignment.Center;
        failure.TextWrapping = TextWrapping.NoWrap;
        failure.TextTrimming = TextTrimming.CharacterEllipsis;

        var stateCell = new Grid { VerticalAlignment = VerticalAlignment.Center };
        stateCell.Children.Add(state);
        stateCell.Children.Add(statusText);
        metrics.Children.Add(duration);
        metrics.Children.Add(stateCell);
        line.Children.Add(kind);
        line.Children.Add(label);
        line.Children.Add(summary);
        line.Children.Add(metrics);
        line.Children.Add(mark);

        var words = new StackPanel();
        words.Children.Add(line);
        words.Children.Add(failure);
        UIElement[] read = [kind, label, summary, duration, state, statusText, mark, failure];
        foreach (var part in read)
        {
            AutomationProperties.SetAccessibilityView(part, AccessibilityView.Raw);
        }

        toggle.Content = words;
        toggle.HorizontalAlignment = HorizontalAlignment.Stretch;
        toggle.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        toggle.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        toggle.Click += (_, _) => Toggle();
        ArrowKeyZone.SetIsItem(toggle, true);
        ToolTipService.SetToolTip(state, null);

        divider.Height = Tokens.Number("DvBorder");
        copy.Text = () => step is { } shown ? TurnLedger.CopyText(shown) : string.Empty;
        top.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        top.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(copy, 1);
        top.Children.Add(toggle);
        top.Children.Add(copy);
        body.Padding = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), Tokens.Number("DvSpace3"));
        fold.Child = body;
        fold.Closed += Emptied;
        Children.Add(divider);
        Children.Add(top);
        Children.Add(fold);
        Loaded += (_, _) => toggle.MinHeight = Targets.Minimum;
        SizeChanged += (_, _) => LayLine();
        this.WhenShownOrRethemed(Paint);
        LayLine();
    }

    #endregion

    #region Properties

    /// <summary>The parameters the conversation draws its tool calls with.</summary>
    public ChatEntryParameters? Parameters { get; set; }

    /// <summary>True while the row shows its call.</summary>
    public bool IsOpen => open;

    internal bool ToggledByPerson { get; private set; }

    /// <summary>True for a row that is all of a turn's work: it shows its copy icon closed as well as open.</summary>
    public bool Alone
    {
        get => alone;
        set
        {
            alone = value;
            copy.Visibility = open || alone ? Visibility.Visible : Visibility.Collapsed;
        }
    }

    /// <summary>True for every row but the first, which a line sets apart from the one above.</summary>
    public bool Divided
    {
        get => divider.Visibility is Visibility.Visible;
        set => divider.Visibility = value ? Visibility.Visible : Visibility.Collapsed;
    }

    #endregion

    #region Public Methods

    public void TakeFocus() => toggle.TakeFocus();

    public void OpenAndTakeFocus()
    {
        chosen = true;
        if (!open)
        {
            SetOpen(true);
        }

        toggle.TakeFocus();
    }

    /// <summary>
    /// Shows the step. A row opens only when the person opens it, or when they just answered the call in it: the
    /// answer's card was as tall as the open row, so the page keeps its height. It then stays as they left it.
    /// </summary>
    public void Show(LedgerStep shown)
    {
        if (step is not null && drawnParameters == Parameters && ChatEntry.SameStep(shown, step))
        {
            return;
        }

        step = shown;
        drawnParameters = Parameters;
        if (chosen is null && Parameters is { } shownWith && shown.Calls.Any(call => shownWith.Answered.Contains(call.Id)))
        {
            chosen = true;
        }

        var wanted = chosen ?? false;
        if (wanted != open)
        {
            SetOpen(wanted);
            return;
        }

        Paint();

        if (open && (drawn is null || !ChatEntry.SameStep(shown, drawn)))
        {
            UpdateBody(shown);
        }
    }

    #endregion

    #region Private Methods

    // On a phone the name owns the first line and the command and outcome share the second. A long plain-language
    // name can therefore be read instead of being squeezed between its icon, duration, state, disclosure, and copy.
    private void LayLine()
    {
        var useNarrow = ActualWidth > 0 && ActualWidth < Tokens.Number("DvEntryWidth");
        label.MaxWidth = ActualWidth > 0 && !useNarrow ? ActualWidth / 2 : double.PositiveInfinity;
        metrics.MaxWidth = ActualWidth > 0 ? ActualWidth / 2 : double.PositiveInfinity;
        if (narrow == useNarrow)
        {
            return;
        }

        narrow = useNarrow;
        line.ColumnDefinitions.Clear();
        line.RowDefinitions.Clear();

        if (useNarrow)
        {
            GridLength[] widths = [GridLength.Auto, new(1, GridUnitType.Star), GridLength.Auto, GridLength.Auto];
            foreach (var width in widths)
            {
                line.ColumnDefinitions.Add(new() { Width = width });
            }

            line.RowDefinitions.Add(new() { Height = GridLength.Auto });
            line.RowDefinitions.Add(new() { Height = GridLength.Auto });
            Place(kind, 0, 0, rowSpan: 2);
            Place(label, 1, 0);
            Grid.SetColumnSpan(label, 2);
            Place(mark, 3, 0);
            Place(summary, 1, 1);
            Place(metrics, 2, 1);
            Grid.SetColumnSpan(metrics, 2);
        }
        else
        {
            GridLength[] widths =
                [GridLength.Auto, GridLength.Auto, new(1, GridUnitType.Star), GridLength.Auto, GridLength.Auto];
            foreach (var width in widths)
            {
                line.ColumnDefinitions.Add(new() { Width = width });
            }

            Place(kind, 0, 0);
            Place(label, 1, 0);
            Grid.SetColumnSpan(label, 1);
            Place(summary, 2, 0);
            Place(metrics, 3, 0);
            Grid.SetColumnSpan(metrics, 1);
            Place(mark, 4, 0);
        }

        label.TextWrapping = useNarrow ? TextWrapping.Wrap : TextWrapping.NoWrap;
        label.MaxLines = useNarrow ? 2 : 1;
    }

    private static void Place(FrameworkElement part, int column, int row, int rowSpan = 1)
    {
        Grid.SetColumn(part, column);
        Grid.SetRow(part, row);
        Grid.SetRowSpan(part, rowSpan);
    }

    private void Toggle()
    {
        ToggledByPerson = true;
        chosen = !open;
        SetOpen(!open);
    }

    private void SetOpen(bool value)
    {
        open = value;
        copy.Visibility = open || alone ? Visibility.Visible : Visibility.Collapsed;

        if (open)
        {
            DrawBody();
        }

        fold.Show(open);
        Paint();
    }

    // What the row showed stays while it closes, and leaves once nothing of it shows.
    private void Emptied()
    {
        if (!open)
        {
            body.Children.Clear();
            drawn = null;
            reasoningView = null;
            liveCallId = null;
        }
    }

    private void Paint()
    {
        if (step is not { } shown)
        {
            return;
        }

        var now = TurnLedger.StateOf(shown);
        var icon = shown.Reasoning is not null ? new ToolIcon(IconName.Thought) : ToolIcons.For(shown.Calls[0].Tool);
        kind.NameOfIcon = icon.Shape;
        kind.ColorToken = icon.ColorToken;
        label.Text = TurnLedger.Label(shown);
        LayLine();
        label.Foreground = Tokens.Brush(this, "DvText");
        summary.Text = TurnLedger.Summary(shown);
        summary.Foreground = Tokens.Brush(this, "DvText2");
        duration.Text = TurnLedger.Duration(shown) ?? string.Empty;
        duration.Visibility = duration.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        duration.Foreground = Tokens.Brush(this, "DvText3");
        failure.Text = TurnLedger.FailureLine(shown) ?? string.Empty;
        failure.Visibility = failure.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        failure.Foreground = Tokens.Brush(this, "DvDanger");

        var decision = TurnLedger.DecisionState(shown);
        var isRunning = now is LedgerState.Running;
        statusText.Text = decision ?? (isRunning ? LedgerRunning : string.Empty);
        statusText.Visibility = statusText.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        statusText.Foreground = Tokens.Brush(this, isRunning ? "DvIon" : "DvText2");
        state.Visibility = statusText.Visibility is Visibility.Visible ? Visibility.Collapsed : Visibility.Visible;
        (state.NameOfIcon, state.Foreground) = now switch
        {
            LedgerState.Failed => (IconName.Close, Tokens.Brush(this, "DvDanger")),
            LedgerState.Stopped => (IconName.Dot, Tokens.Brush(this, "DvText3")),
            _ => (IconName.Check, Tokens.Brush(this, "DvText3")),
        };

        mark.NameOfIcon = open ? IconName.ChevronDown : IconName.ChevronRight;
        mark.Foreground = Tokens.Brush(this, "DvText3");
        divider.Background = Tokens.Brush(this, "DvLine");

        var name = TurnLedger.RowName(shown);
        AutomationProperties.SetName(toggle, name);
        AutomationProperties.SetItemStatus(toggle, open ? "Expanded" : "Collapsed");
        ToolTipService.SetToolTip(toggle, name);
    }

    #endregion

    #region Opened

    private void UpdateBody(LedgerStep shown)
    {
        if (shown.Reasoning is { } reasoning && reasoningView is not null
            && body.Children.Count == 1 && ReferenceEquals(body.Children[0], reasoningView))
        {
            drawn = shown;
            reasoningView.Streaming = shown.Thinking;
            reasoningView.Text = reasoning;
            return;
        }

        if (shown is { Reasoning: null, IsGroup: false }
            && shown.Calls[0] is { IsLive: true, Output.Count: > 0 } liveCall
            && liveCallId == liveCall.Id
            && liveOutput.Parent is not null)
        {
            drawn = shown;
            liveOutput.Show(null, null, liveCall.Output);
            return;
        }

        DrawBody();
    }

    private void DrawBody()
    {
        if (step is not { } shown)
        {
            return;
        }

        drawn = shown;
        reasoningView = null;
        liveCallId = null;
        body.Children.Clear();

        switch (shown)
        {
            case { Reasoning: { } reasoning }:
                reasoningView = new MarkdownView { Text = reasoning, Streaming = shown.Thinking };
                body.Children.Add(reasoningView);
                break;
            case { IsGroup: true }:
                var calls = new StackPanel();
                foreach (var call in shown.Calls)
                {
                    var row = new LedgerRow { Parameters = Parameters, Divided = calls.Children.Count > 0 };
                    row.Show(new LedgerStep([call], null, false));
                    calls.Children.Add(row);
                }

                body.Children.Add(calls);
                break;
            default:
                DrawCall(shown.Calls[0]);
                break;
        }
    }

    // The call as it was asked and as it ended: its command or arguments, then what it printed, then its result.
    private void DrawCall(ToolCard card)
    {
        if (card.Tool is "sandbox.run" && CommandOf(card) is { Length: > 0 } command)
        {
            body.Children.Add(new CodeBlock { Code = command, CodeLanguage = CodeContent.ShellLabel, Bounded = true });
        }
        else if (card.Facts.Count > 0)
        {
            body.Children.Add(Pieces.Facts(card.Facts));
        }
        else if (!card.ShowsAllArguments)
        {
            body.Children.Add(Pieces.Part(ToolCallCardViewModel.ArgumentsTitle, new CodeBlock { Code = card.Arguments, CodeLanguage = "json", Bounded = true }));
        }

        if (card.Output.Count > 0)
        {
            body.Children.Add(Pieces.Part(ToolCallCardViewModel.OutputTitle, Output(card)));
        }

        if (card.HasScreenPreview && Parameters?.ReadScreen is { } read)
        {
            body.Children.Add(new ScreenPreviewButton(card.Id, read));
        }

        if (card.Result is { } result || card.ExitCode is not null)
        {
            var part = Pieces.Part(ToolCallCardViewModel.ResultTitle);
            if (TurnLedger.ExitLine(card) is { } exit)
            {
                part.Children.Add(Pieces.Quiet(exit));
            }

            if (card.Result is { } text)
            {
                part.Children.Add(new CodeBlock { Code = text, CodeLanguage = card.ResultLanguage, Bounded = true, CopyLabel = OutputWords.CopyOutput });
            }

            body.Children.Add(part);
        }
    }

    // While the call runs, its output streams into one box. Once it ended, what it printed is drawn by what it holds,
    // and its error stream stays tagged and colored under it.
    private StackPanel Output(ToolCard card)
    {
        var shown = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        (liveOutput.Parent as Panel)?.Children.Remove(liveOutput);

        if (card.IsLive)
        {
            liveCallId = card.Id;
            liveOutput.Show(null, null, card.Output);
            shown.Children.Add(liveOutput);
            return shown;
        }

        var printed = OutputWords.CopyText(card.Output.Where(piece => piece.Stream is not OutputWords.ErrorStream));
        List<ToolOutputPiece> errors = [.. card.Output.Where(piece => piece.Stream is OutputWords.ErrorStream)];

        if (printed.Length > 0)
        {
            shown.Children.Add(new CodeBlock { Code = printed, CodeLanguage = ToolCallCardViewModel.OutputTitle, Bounded = true, CopyLabel = OutputWords.CopyOutput });
        }

        if (errors.Count > 0)
        {
            liveOutput.Show(null, null, errors);
            shown.Children.Add(liveOutput);
        }

        return shown;
    }

    private static string? CommandOf(ToolCard card) =>
        ToolResults.Read(card.Arguments) is { Form: ResultForm.Whole } read ? ToolResults.StringOf(read.Value, "command") : null;

    #endregion

    #region Fixed Words

    public const string LedgerRunning = "Running";

    #endregion
}
