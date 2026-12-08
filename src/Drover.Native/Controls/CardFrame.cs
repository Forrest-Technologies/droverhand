namespace Drover.Native.Controls;

/// <summary>The common surface for a bot's card, from its title through its actions and status.</summary>
internal sealed class CardFrame : Grid
{
    #region Private Fields

    private readonly Facet frame = new() { Role = FacetRole.Frame };

    private readonly StackPanel parts = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly FlowPanel header = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly TextBlock title = Heading();

    private readonly Badge state = new() { Kind = BadgeKind.Warn, Wraps = true };

    private readonly TextBlock detail = Styles.Text(null, "DvTextSecondary");

    private readonly StatusNote note = new();

    private readonly bool bare;

    private string? edge;

    #endregion

    #region Constructors

    public CardFrame(bool bare)
    {
        this.bare = bare;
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

    #endregion

    #region Public Methods

    public void Show(string name, string heading, string? text, bool waitsForAnswer, string? noteText, NoteKind kind) =>
        Show(name, heading, text, waitsForAnswer ? CardStates.Waiting : null, BadgeKind.Warn, noteText, kind);

    public void Show(
        string name,
        string heading,
        string? text,
        string? stateText,
        BadgeKind stateKind,
        string? noteText,
        NoteKind kind)
    {
        title.Text = heading;
        state.Kind = stateKind;
        state.Text = stateText ?? string.Empty;
        state.Visibility = string.IsNullOrEmpty(stateText) ? Visibility.Collapsed : Visibility.Visible;
        detail.Text = text ?? string.Empty;
        detail.Visibility = bare || string.IsNullOrEmpty(text) ? Visibility.Collapsed : Visibility.Visible;
        note.Kind = kind;
        note.Text = noteText;
        AutomationProperties.SetName(this, name);
        if (header.Visibility is Visibility.Visible)
        {
            AutomationProperties.SetLabeledBy(this, title);
        }

        Paint();
    }

    // The disclosure keeps its own focusable header and expand/collapse peer inside the shared surface.
    public void UseDisclosureHeader(UIElement toggle)
    {
        parts.Children.Remove(header);
        parts.Children.Insert(0, toggle);
        detail.Visibility = Visibility.Collapsed;
        Actions.Visibility = Visibility.Collapsed;
    }

    public void UseNotes(params UIElement[] notes)
    {
        parts.Children.Remove(note);
        foreach (var item in notes)
        {
            parts.Children.Add(item);
        }
    }

    public void SetInset(string token)
    {
        var inset = Tokens.Number(token);
        frame.Padding = new(inset, Tokens.Number("DvSpace3"), inset, Tokens.Number("DvSpace4"));
    }

    public void SetEdge(string? token)
    {
        edge = token;
        Paint();
    }

    public void SetTitleToolTip(string text) => ToolTipService.SetToolTip(title, text);

    public static TextBlock Heading()
    {
        var heading = Styles.Text(null, "DvTextLabel");
        heading.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
        AutomationProperties.SetHeadingLevel(heading, AutomationHeadingLevel.Level2);
        return heading;
    }

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Group);

    private void Paint()
    {
        frame.Fill = Tokens.Brush(this, "DvBg2");
        frame.Edge = Tokens.Brush(this, edge ?? "DvLine");
    }

    #endregion
}
