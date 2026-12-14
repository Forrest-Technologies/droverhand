namespace Drover.Native.Controls;

/// <summary>
/// A few choices side by side, one of them taken. A line and a heavier label mark the choice; one that
/// cannot be taken is dimmed and struck through. One tab stop: the arrow keys move the choice.
/// </summary>
public sealed class SegmentedControl : Grid
{
    #region Private Fields

    private readonly Border box = new();

    private readonly Choices row = new();

    #endregion

    #region Constructors

    public SegmentedControl()
    {
        HorizontalAlignment = HorizontalAlignment.Left;
        box.Child = row;
        box.Padding = new(Tokens.Number("DvFocusOffset"));
        box.BorderThickness = new(Tokens.Number("DvBorder"));
        box.CornerRadius = new(Tokens.Number("DvRadiusControl"));
        Children.Add(box);
        this.WhenShownOrRethemed(Show);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty LabelProperty =
        Dp.Register<SegmentedControl, string>(nameof(Label), string.Empty, control => control.Show());

    public static readonly DependencyProperty OptionsProperty =
        Dp.Register<SegmentedControl, IReadOnlyList<SegmentOption<string>>>(nameof(Options), [], control => control.Show());

    public static readonly DependencyProperty ValueProperty =
        Dp.Register<SegmentedControl, string?>(nameof(Value), null, control => control.Show());

    public static readonly DependencyProperty DisabledProperty =
        Dp.Register<SegmentedControl, bool>(nameof(Disabled), false, control => control.Show());

    public static readonly DependencyProperty FillsProperty =
        Dp.Register<SegmentedControl, bool>(nameof(Fills), false, control => control.Show());

    /// <summary>What is being chosen. Read to assistive technology as the group's name.</summary>
    public string Label
    {
        get => (string)GetValue(LabelProperty);
        set => SetValue(LabelProperty, value);
    }

    /// <summary>The choices. A value is text here: a screen that chooses between enum members passes their names.</summary>
    public IReadOnlyList<SegmentOption<string>> Options
    {
        get => (IReadOnlyList<SegmentOption<string>>)GetValue(OptionsProperty);
        set => SetValue(OptionsProperty, value);
    }

    /// <summary>The value of the chosen option. It can be bound both ways.</summary>
    public string? Value
    {
        get => (string?)GetValue(ValueProperty);
        set => SetValue(ValueProperty, value);
    }

    public bool Disabled
    {
        get => (bool)GetValue(DisabledProperty);
        set => SetValue(DisabledProperty, value);
    }

    /// <summary>
    /// Spans the width it is given. Choices share the space equally unless a longer label needs more room.
    /// </summary>
    public bool Fills
    {
        get => (bool)GetValue(FillsProperty);
        set => SetValue(FillsProperty, value);
    }

    /// <summary>Width for one strip of choices with up to two lines of whole words per label, including the frame.</summary>
    public double MinimumWidth => row.Children.Cast<SegmentButton>().Sum(item => item.Least)
        + 2 * (box.BorderThickness.Left + box.Padding.Left);

    #endregion

    #region Private Methods

    private void Show()
    {
        var hadFocus = row.Children.OfType<SegmentButton>().Any(segment => segment.FocusState is not FocusState.Unfocused);
        var tabStop = Options.FirstOrDefault(option => option.Value == Value && !option.Disabled) ?? Options.FirstOrDefault(option => !option.Disabled);

        HorizontalAlignment = Fills ? HorizontalAlignment.Stretch : HorizontalAlignment.Left;
        box.BorderBrush = Tokens.Brush(this, "DvEdge");
        AutomationProperties.SetName(row, Label);
        row.Children.Clear();
        row.Fills = Fills;
        box.Background = Tokens.Brush(this, "DvBg0");

        foreach (var option in Options)
        {
            var chosen = option.Value == Value;
            var segment = new SegmentButton
            {
                Content = Words(option, chosen),
                HorizontalAlignment = HorizontalAlignment.Stretch,
                FontSize = Tokens.Number("DvText13"),
                Padding = Tokens.Space("DvSpace2", "DvSpace1"),
                Least = LeastWidth(option),
                MinWidth = Targets.Minimum,
                Fill = chosen ? "DvBg3" : null,
                Underline = chosen ? "DvText2" : null,
                HoverFill = "DvBg3",
                Ink = chosen ? "DvText" : "DvText2",
                HoverInk = "DvText",
                RingInside = true,
                IsEnabled = !Disabled && !option.Disabled,
                IsTabStop = option == tabStop,
                FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[chosen ? "DvWeightHeading" : "DvWeightLabel"],
            };
            AutomationProperties.SetName(segment, option.Label);
            AutomationProperties.SetItemStatus(segment, chosen ? "Selected" : string.Empty);
            segment.Click += (_, _) => Value = option.Value;
            segment.KeyDown += (_, key) => Move(option, key);

            row.Children.Add(segment);

            if (chosen && hadFocus)
            {
                segment.Loaded += (_, _) => segment.TakeFocus();
            }
        }
    }

    // Measure in the chosen weight so selecting another option cannot rearrange the strip. Long names
    // can break at a space. Once the first line is longer, moving more words to it can only need more room.
    private static double LeastWidth(SegmentOption<string> option)
    {
        var probe = new TextBlock
        {
            FontFamily = Tokens.FontUi,
            FontSize = Tokens.Number("DvText13"),
            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"],
        };

        double WidthOf(string line)
        {
            probe.Text = line;
            probe.Measure(new(double.PositiveInfinity, double.PositiveInfinity));
            return probe.DesiredSize.Width;
        }

        var label = option.Label;
        var width = WidthOf(label);
        for (var split = label.IndexOf(' '); split >= 0; split = label.IndexOf(' ', split + 1))
        {
            var first = WidthOf(label[..split]);
            var second = WidthOf(label[(split + 1)..]);
            width = Math.Min(width, Math.Max(first, second));
            if (first >= second)
            {
                break;
            }
        }

        return Math.Max(Targets.Minimum, Math.Ceiling(width) + 2 * Tokens.Number("DvSpace2"));
    }

    // A choice that cannot be taken is struck through, so it is not told by color alone.
    private static TextBlock Words(SegmentOption<string> option, bool chosen)
    {
        var words = new TextBlock { Text = option.Label, TextWrapping = TextWrapping.Wrap };
        words.TextAlignment = TextAlignment.Center;
        words.TextDecorations = option.Disabled && !chosen ? Windows.UI.Text.TextDecorations.Strikethrough : Windows.UI.Text.TextDecorations.None;
        return words;
    }

    private void Move(SegmentOption<string> from, KeyRoutedEventArgs key)
    {
        List<SegmentOption<string>> open = [.. Options.Where(option => !option.Disabled)];
        if (open.Count == 0)
        {
            return;
        }

        var current = open.IndexOf(from);
        int? next = key.Key switch
        {
            VirtualKey.Right or VirtualKey.Down => (current + 1) % open.Count,
            VirtualKey.Left or VirtualKey.Up => (current - 1 + open.Count) % open.Count,
            _ => null,
        };

        if (next is { } index)
        {
            key.Handled = true;
            Value = open[index].Value;
        }
    }

    #endregion

    #region Nested Types

    // Keep a single radio group and tab stop when the parent shrinks. A strip that would wrap
    // a label onto a third line becomes a vertical list in the same order.
    private sealed class Choices : Panel
    {
        #region Private Fields

        private bool stacked;

        #endregion

        #region Properties

        public bool Fills { get; set; }

        #endregion

        #region Overrides

        protected override Size MeasureOverride(Size availableSize)
        {
            var natural = 0d;
            var minimum = 0d;
            foreach (SegmentButton item in Children)
            {
                item.Measure(new(double.PositiveInfinity, double.PositiveInfinity));
                item.Span = Math.Max(item.Least, item.DesiredSize.Width);
                natural += item.Span;
                minimum += item.Least;
            }

            var width = Fills && double.IsFinite(availableSize.Width)
                ? availableSize.Width : Math.Min(natural, availableSize.Width);
            stacked = width < minimum;
            if (!stacked && (Fills || width < natural))
            {
                // Give long labels their space first. The remaining choices share what is left equally.
                var left = width;
                var count = Children.Count;
                foreach (var item in Children.Cast<SegmentButton>().OrderByDescending(item => item.Least))
                {
                    item.Span = Math.Max(item.Least, left / count);
                    left -= item.Span;
                    count--;
                }
            }

            var height = 0d;
            foreach (SegmentButton item in Children)
            {
                item.Measure(new(stacked ? width : item.Span, double.PositiveInfinity));
                height = stacked ? height + item.DesiredSize.Height : Math.Max(height, item.DesiredSize.Height);
            }

            return new(width, height);
        }

        protected override Size ArrangeOverride(Size finalSize)
        {
            var offset = 0d;
            foreach (SegmentButton item in Children)
            {
                if (stacked)
                {
                    item.Arrange(new(0, offset, finalSize.Width, item.DesiredSize.Height));
                    offset += item.DesiredSize.Height;
                }
                else
                {
                    item.Arrange(new(offset, 0, item.Span, finalSize.Height));
                    offset += item.Span;
                }
            }

            return finalSize;
        }

        #endregion
    }

    private sealed class SegmentButton : PlainButton
    {
        #region Properties

        public double Least { get; init; }

        public double Span { get; set; }

        #endregion

        #region Overrides

        protected override AutomationPeer OnCreateAutomationPeer() => new RoleButtonPeer(this, AutomationControlType.RadioButton);

        #endregion
    }

    #endregion
}
