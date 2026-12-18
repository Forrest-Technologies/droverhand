namespace Drover.Native.Chat;

/// <summary>
/// The work a bot did between two things it said, as one quiet list (<see cref="TurnLedger"/>) in one frame. Closed,
/// it is one line: what was done in order, then the number of steps, the time they took and any that failed, with a
/// copy icon beside it that copies every step. Opened,
/// it shows a single line row for each step, and a row opens to the call itself. An approval reveals its row while
/// work runs, then returns to the summary after success. Opening or closing a row by hand keeps that choice.
/// Both ease open and closed through a <see cref="Fold"/>.
/// Work of one step is that row alone, with no line above it. The arrow keys, Home, and End move
/// between rows. While a step runs, the frame's edge lies still in the theme's own color; what moves is the trail at
/// the live edge of the conversation.
/// </summary>
public sealed class WorkLedger : Grid
{
    #region Private Fields

    private readonly Facet frame = new();

    private readonly StackPanel column = new();

    // The frame's own corner, one line in: the fill under the pointer follows the frame and leaves its edge showing.
    private readonly PlainButton toggle = new() { HoverFill = "DvBg2", RingInside = true, Radius = "DvRadiusCard", Margin = new(Tokens.Number("DvBorder")) };

    private readonly TextBlock gist = Styles.Text(null, "DvTextLabel");

    private readonly TextBlock facts = Styles.Text(null, "DvTextCaption");

    private readonly Icon mark = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly Grid line = new() { ColumnSpacing = Tokens.Number("DvSpace2") };

    private readonly Grid top = new();

    private readonly CopyButton copy = new() { Label = TurnLedger.CopyWork, Ink = "DvText3", VerticalAlignment = VerticalAlignment.Center };

    private readonly Border divider = new();

    private readonly StackPanel rows = new();

    private readonly Fold fold = new();

    private readonly ArrowKeyZone zone = new();

    private IReadOnlyList<LedgerStep> steps = [];

    private ChatEntryParameters? drawnParameters;

    private bool drawn;

    private bool open;

    private bool followingAnswer;

    private bool? narrow;

    #endregion

    #region Constructors

    public WorkLedger()
    {
        gist.TextTrimming = facts.TextTrimming = TextTrimming.CharacterEllipsis;
        facts.TextWrapping = TextWrapping.NoWrap;
        gist.VerticalAlignment = facts.VerticalAlignment = VerticalAlignment.Center;

        line.Children.Add(gist);
        line.Children.Add(facts);
        line.Children.Add(mark);
        foreach (var part in new FrameworkElement[] { gist, facts, mark })
        {
            AutomationProperties.SetAccessibilityView(part, AccessibilityView.Raw);
        }

        toggle.Content = line;
        toggle.HorizontalAlignment = HorizontalAlignment.Stretch;
        toggle.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        toggle.Padding = Tokens.Space("DvSpace2", "DvSpace1");
        toggle.Click += (_, _) => Toggle();
        divider.Height = Tokens.Number("DvBorder");

        copy.Text = () => TurnLedger.CopyText(steps);
        top.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        top.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(copy, 1);
        top.Children.Add(toggle);
        top.Children.Add(copy);

        zone.Items = rows;
        column.Children.Add(top);
        column.Children.Add(divider);
        fold.Child = zone;
        column.Children.Add(fold);
        frame.Children.Add(column);
        Children.Add(frame);
        Loaded += (_, _) => toggle.MinHeight = Targets.Minimum;
        SizeChanged += (_, _) => LayHeader();
        this.WhenShownOrRethemed(Paint);
        LayHeader();
    }

    #endregion

    #region Properties

    /// <summary>The parameters the conversation draws its tool calls with.</summary>
    public ChatEntryParameters? Parameters { get; set; }

    #endregion

    #region Public Methods

    /// <summary>Shows the work's steps. The list stays open or closed, and an open row stays open, as the work grows.</summary>
    public void Show(IReadOnlyList<LedgerStep> shown)
    {
        if (drawn && drawnParameters == Parameters && ChatEntry.SameLedger(shown, steps))
        {
            return;
        }

        drawn = true;
        drawnParameters = Parameters;
        steps = shown;
        if (followingAnswer && rows.Children.OfType<LedgerRow>().Any(row => row.ToggledByPerson))
        {
            followingAnswer = false;
        }

        // Hand focus back before the completed steps replace the rows that held it.
        if (followingAnswer && Summed && steps.All(step => TurnLedger.StateOf(step) is LedgerState.Done))
        {
            followingAnswer = false;
            open = false;
            if (FocusIsInRows())
            {
                toggle.TakeFocus();
            }
        }

        zone.Label = TurnLedger.ListName(shown);
        Keyed.Sync(rows, shown, step => step.Key, _ => new LedgerRow(), (row, step) =>
        {
            row.Parameters = Parameters;
            row.Show(step);
        });

        for (var index = 0; index < rows.Children.Count; index++)
        {
            var row = (LedgerRow)rows.Children[index];
            row.Divided = index > 0;
            row.Alone = shown.Count == 1;
        }

        // A lone row the person opened stays in view when a second step puts a line above it.
        if (Summed && toggle.Visibility is not Visibility.Visible && rows.Children.OfType<LedgerRow>().Any(row => row.IsOpen))
        {
            open = true;
            followingAnswer = steps.Any(step => step.Calls.Any(call => Parameters?.Answered.Contains(call.Id) is true));
        }

        Paint();
    }

    internal bool FocusCall(Guid callId)
    {
        if (Visibility is not Visibility.Visible)
        {
            return false;
        }

        for (var index = 0; index < steps.Count; index++)
        {
            if (steps[index].Calls.Any(call => call.Id == callId))
            {
                if (Summed && !open)
                {
                    followingAnswer = Parameters?.Answered.Contains(callId) is true;
                    open = true;
                    Paint();
                }

                ((LedgerRow)rows.Children[index]).OpenAndTakeFocus();
                return true;
            }
        }

        return false;
    }

    #endregion

    #region Private Methods

    // One step needs no line to sum it up: its row is the line.
    private bool Summed => steps.Count > 1;

    private void Toggle()
    {
        followingAnswer = false;
        open = !open;
        Paint();
    }

    // On a phone the summary keeps the full row and the facts move below it. Keeping counts and time beside the
    // summary made a useful title collapse to a few letters once the copy action and disclosure mark took their room.
    private void LayHeader()
    {
        var useNarrow = ActualWidth > 0 && ActualWidth < Tokens.Number("DvEntryWidth");
        if (narrow == useNarrow)
        {
            return;
        }

        narrow = useNarrow;
        line.ColumnDefinitions.Clear();
        line.RowDefinitions.Clear();
        SetRow(gist, 0);
        SetColumn(gist, 0);
        SetColumnSpan(gist, 1);
        SetRow(facts, useNarrow ? 1 : 0);
        SetColumn(facts, useNarrow ? 0 : 1);
        SetColumnSpan(facts, useNarrow ? 2 : 1);
        SetRow(mark, 0);
        SetColumn(mark, useNarrow ? 1 : 2);

        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        if (useNarrow)
        {
            line.RowDefinitions.Add(new() { Height = GridLength.Auto });
            line.RowDefinitions.Add(new() { Height = GridLength.Auto });
        }
        else
        {
            line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        }

        gist.TextWrapping = useNarrow ? TextWrapping.Wrap : TextWrapping.NoWrap;
        gist.MaxLines = useNarrow ? 2 : 1;
    }

    private bool FocusIsInRows()
    {
        var current = XamlRoot is { } root ? FocusManager.GetFocusedElement(root) as DependencyObject : null;
        while (current is not null && !ReferenceEquals(current, this))
        {
            if (ReferenceEquals(current, rows))
            {
                return true;
            }

            current = VisualTreeHelper.GetParent(current);
        }

        return false;
    }

    private void Paint()
    {
        var running = steps.Any(step => TurnLedger.StateOf(step) is LedgerState.Running);
        frame.Cut = Tokens.Number("DvCut");
        frame.Fill = Tokens.Brush(this, "DvBg1");
        frame.Edge = Tokens.Brush(this, "DvLine");

        if (Summed && !open && fold.IsOpen && FocusIsInRows())
        {
            toggle.TakeFocus();
        }

        // Rows that were never under a line are simply there; a line's rows ease open and closed under it.
        var wasSummed = toggle.Visibility is Visibility.Visible;
        toggle.Visibility = top.Visibility = Summed ? Visibility.Visible : Visibility.Collapsed;
        divider.Visibility = Summed && open ? Visibility.Visible : Visibility.Collapsed;
        fold.Show(!Summed || open, eased: Summed && wasSummed);
        divider.Background = Tokens.Brush(this, "DvLine");

        gist.Text = TurnLedger.Gist(steps);
        gist.Foreground = Tokens.Brush(this, "DvText");
        facts.Text = TurnLedger.Facts(steps);
        facts.Foreground = Tokens.Brush(this, running ? "DvIon" : "DvText3");
        mark.NameOfIcon = open ? IconName.ChevronDown : IconName.ChevronRight;
        mark.Foreground = Tokens.Brush(this, "DvText3");

        var name = $"{gist.Text}, {facts.Text.Replace(" · ", ", ", StringComparison.Ordinal)}";
        AutomationProperties.SetName(toggle, name);
        AutomationProperties.SetItemStatus(toggle, open ? "Expanded" : "Collapsed");
        ToolTipService.SetToolTip(toggle, name);
    }

    #endregion
}
