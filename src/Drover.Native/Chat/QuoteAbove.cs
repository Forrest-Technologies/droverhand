namespace Drover.Native.Chat;

/// <summary>A card's question, or another message's excerpt, joined to the message below by a quiet hook.</summary>
public sealed class QuoteAbove : Grid
{
    #region Private Fields

    private readonly Grid surface = new();

    private readonly Facet frame = new() { Role = FacetRole.Control };

    private readonly PlainButton button = new()
    {
        Fill = null,
        HoverFill = null,
        Line = null,
        Radius = null,
        RingInside = true,
        Padding = new(0, Tokens.Number(Targets.IsCoarse ? "DvSpace2" : "DvSpace1")),
        MinHeight = Targets.Minimum,
        HorizontalAlignment = HorizontalAlignment.Stretch,
        HorizontalContentAlignment = HorizontalAlignment.Stretch,
    };

    private readonly StackPanel lines = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly TextBlock author = Styles.Text(null, "DvTextCaption");

    private readonly TextBlock text = Styles.Text(null, "DvTextSecondary");

    private readonly TextBlock note = Styles.Text(null, "DvTextCaption");

    private readonly Polyline hook = new();

    private QuoteView? quote;

    #endregion

    #region Constructors

    public QuoteAbove()
    {
        HorizontalAlignment = HorizontalAlignment.Right;
        RowDefinitions.Add(new() { Height = GridLength.Auto });
        RowDefinitions.Add(new() { Height = new(Tokens.Number("DvSpace2")) });

        author.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        author.Foreground = Tokens.Brush(this, "DvText3");
        author.TextWrapping = TextWrapping.NoWrap;
        author.TextTrimming = TextTrimming.CharacterEllipsis;
        author.MaxLines = 1;
        text.FontSize = Tokens.Number("DvText13");
        text.LineHeight = Tokens.Number("DvLine13");
        text.Foreground = Tokens.Brush(this, "DvText2");
        text.TextWrapping = TextWrapping.Wrap;
        text.TextTrimming = TextTrimming.CharacterEllipsis;
        text.MaxLines = 2;
        note.Foreground = Tokens.Brush(this, "DvText3");
        note.TextWrapping = TextWrapping.NoWrap;
        note.TextTrimming = TextTrimming.CharacterEllipsis;
        note.MaxLines = 1;

        lines.Children.Add(author);
        lines.Children.Add(text);
        lines.Children.Add(note);
        frame.Padding = Tokens.Space("DvSpace3", "DvSpace2");
        frame.Children.Add(lines);
        hook.HorizontalAlignment = HorizontalAlignment.Right;
        hook.Width = Tokens.Number("DvSpace3") + Tokens.Number("DvIconStroke");
        hook.Height = Tokens.Number("DvSpace2");
        hook.Stretch = Stretch.None;
        hook.StrokeThickness = Tokens.Number("DvIconStroke");
        hook.StrokeLineJoin = PenLineJoin.Miter;
        button.Click += (_, _) =>
        {
            if (quote is { Reachable: true })
            {
                Pressed?.Invoke(quote);
            }
        };
        button.GotFocus += (_, _) => Paint();
        button.LostFocus += (_, _) => Paint();
        SizeChanged += (_, _) => DrawHook();
        Children.Add(surface);
        SetRow(hook, 1);
        Children.Add(hook);
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    /// <summary>A composer draft has no hook to a sent bubble and fills the field's width.</summary>
    public bool Draft { get; set; }

    /// <summary>Raised when a reachable quote is pressed.</summary>
    public event Action<QuoteView>? Pressed;

    #endregion

    #region Public Methods

    public void Show(QuoteView? shown, string botName, bool alignRight = true)
    {
        quote = shown;
        var side = alignRight ? HorizontalAlignment.Right : HorizontalAlignment.Left;
        HorizontalAlignment = Draft ? HorizontalAlignment.Stretch : side;
        hook.HorizontalAlignment = side;
        DrawHook();
        hook.Visibility = Draft ? Visibility.Collapsed : Visibility.Visible;
        RowDefinitions[1].Height = new(Draft ? 0 : Tokens.Number("DvSpace2"));
        Visibility = shown is null ? Visibility.Collapsed : Visibility.Visible;
        if (shown is not { } value)
        {
            return;
        }

        var words = value.Text ?? $"{botName}'s question";
        author.Text = value.Author ?? string.Empty;
        author.Visibility = value.Author is null ? Visibility.Collapsed : Visibility.Visible;
        text.Text = words;
        note.Text = value.Note ?? string.Empty;
        note.Visibility = value.Note is null ? Visibility.Collapsed : Visibility.Visible;

        var reachable = value.Reachable;
        if (reachable)
        {
            if (!surface.Children.Contains(button))
            {
                surface.Children.Clear();
                button.Content = frame;
                surface.Children.Add(button);
            }
            AutomationProperties.SetName(
                button,
                value.Author switch
                {
                    null => $"Show the question: {words}",
                    "You" => $"Show your message: {words}",
                    _ => $"Show {value.Author}'s message: {words}",
                });
        }
        else if (!surface.Children.Contains(frame))
        {
            surface.Children.Clear();
            button.Content = null;
            surface.Children.Add(frame);
        }

        Paint();
    }

    #endregion

    #region Private Methods

    private void DrawHook()
    {
        var height = Tokens.Number("DvSpace2");
        var cut = Tokens.Number("DvIconStroke");
        var width = hook.Width;
        hook.Points = hook.HorizontalAlignment is HorizontalAlignment.Right
            ? [new(0, 0), new(0, height - cut), new(cut, height), new(width, height)]
            : [new(width, 0), new(width, height - cut), new(width - cut, height), new(0, height)];
    }

    private void Paint()
    {
        frame.Fill = Tokens.Brush(this, "DvBg2");
        frame.Edge = Tokens.Brush(this, "DvLine");
        frame.Ring = button.FocusState is FocusState.Keyboard ? Tokens.Brush(this, Tokens.Focus) : null;
        hook.Stroke = Tokens.Brush(this, "DvLine");
        author.Foreground = Tokens.Brush(this, "DvText3");
        text.Foreground = Tokens.Brush(this, "DvText2");
        note.Foreground = Tokens.Brush(this, "DvText3");
    }

    #endregion
}
