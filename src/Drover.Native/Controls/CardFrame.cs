namespace Drover.Native.Controls;

/// <summary>The common surface for a bot's card, from its title through its actions and status.</summary>
internal sealed class CardFrame : Grid
{
    #region Private Fields

    private readonly SolidColorBrush transparent = new(Microsoft.UI.Colors.Transparent);

    private readonly Facet frame = new() { Role = FacetRole.Frame };

    private readonly StackPanel parts = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly FlowPanel header = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly TextBlock title = Styles.Text(null);

    private readonly Badge state = new() { Kind = BadgeKind.Warn, Wraps = true };

    private readonly TextBlock detail = Styles.Text(null, "DvTextSecondary");

    private readonly StatusNote note = new();

    // A disclosure's parts open and close through this. A plain card's parts are always there.
    private readonly Fold fold = new();

    private readonly bool bare;

    private string? edge;

    private bool disclosure;

    private bool inline;

    #endregion

    #region Constructors

    public CardFrame(bool bare, bool fileTitle = false)
    {
        this.bare = bare;
        var weight = fileTitle ? "DvWeightLabel" : "DvWeightHeading";
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[weight];
        if (fileTitle)
        {
            title.MaxLines = 1;
            title.TextWrapping = TextWrapping.NoWrap;
            title.TextTrimming = TextTrimming.CharacterEllipsis;
        }
        else
        {
            AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level2);
        }
        header.Children.Add(title);
        header.Children.Add(state);
        parts.Children.Add(header);
        parts.Children.Add(detail);
        parts.Children.Add(Body);
        parts.Children.Add(Actions);
        parts.Children.Add(note);
        if (bare)
        {
            header.Visibility = detail.Visibility = Body.Visibility = Visibility.Collapsed;
            parts.Spacing = Tokens.Number("DvSpace2");
            Children.Add(parts);
        }
        else
        {
            SetInset("DvSpace4");
            frame.Children.Add(parts);
            Children.Add(frame);
            this.WhenShownOrRethemed(Paint);
        }
    }

    #endregion

    #region Properties

    public ContentPresenter Body { get; } = new();

    public FlowPanel Actions { get; } = new() { Gap = Tokens.Number("DvSpace2") };

    /// <summary>Raised once a closed disclosure shows nothing of its parts any more.</summary>
    public event Action? DisclosureClosed;

    #endregion

    #region Public Methods

    public void Show(
        string name,
        string? heading,
        string? text,
        bool waitsForAnswer,
        string? noteText,
        NoteKind kind) =>
        Show(name, heading, text, waitsForAnswer ? CardStates.Waiting : null, BadgeKind.Warn, noteText, kind);

    public void Show(
        string name,
        string? heading,
        string? text,
        string? stateText,
        BadgeKind stateKind,
        string? noteText,
        NoteKind kind)
    {
        title.Text = heading ?? string.Empty;
        header.Visibility = bare || heading is null ? Visibility.Collapsed : Visibility.Visible;
        state.Kind = stateKind;
        state.Text = stateText ?? string.Empty;
        state.Visibility = string.IsNullOrEmpty(stateText) ? Visibility.Collapsed : Visibility.Visible;
        detail.Text = text ?? string.Empty;
        detail.Visibility = bare || string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        note.Kind = kind;
        note.Text = noteText;
        AutomationProperties.SetName(this, name);
        AutomationProperties.SetLabeledBy(this, header.Visibility is Visibility.Visible ? title : null);

        Paint();
    }

    // The disclosure keeps its own focusable header and expand/collapse peer inside the shared surface.
    public void UseDisclosureHeader(UIElement toggle)
    {
        parts.Children.Remove(header);
        disclosure = true;
        frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
        frame.RowDefinitions.Add(new() { Height = GridLength.Auto });
        frame.Children.Remove(parts);
        fold.Child = parts;
        fold.Closed += () => DisclosureClosed?.Invoke();
        SetRow(fold, 1);
        frame.Children.Add(fold);
        frame.Children.Add(toggle);
        detail.Visibility = Visibility.Collapsed;
        Actions.Visibility = Visibility.Collapsed;
    }

    public void ShowDisclosure(string name, bool open, string inset, string edge)
    {
        AutomationProperties.SetName(this, name);
        fold.Show(open);
        SetInset(inset);
        SetEdge(edge);
    }

    public void UseNotes(params UIElement[] notes)
    {
        parts.Children.Remove(note);
        foreach (var item in notes)
        {
            parts.Children.Add(item);
        }
    }

    public void SetEdge(string? token)
    {
        edge = token;
        Paint();
    }

    public void SetTitleToolTip(string text) => ToolTipService.SetToolTip(title, text);

    public void SetInline(bool value)
    {
        inline = value;
        SetInset("DvSpace4");
    }

    public void SetEdgeBrush(Brush brush) => frame.Edge = brush;

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Group);

    private void SetInset(string token)
    {
        var inset = Tokens.Number(token);
        var bottom = Tokens.Number("DvSpace4");
        frame.Padding = disclosure || inline ? new(0) : new(inset, Tokens.Number("DvSpace3"), inset, bottom);
        parts.Margin = disclosure ? new(inset, Tokens.Number("DvSpace2"), inset, bottom) : new(0);
    }

    private void Paint()
    {
        frame.Fill = inline ? transparent : Tokens.Brush(this, "DvBg2");
        frame.Edge = inline ? transparent : Tokens.Brush(this, edge ?? "DvLine");
    }

    #endregion
}
