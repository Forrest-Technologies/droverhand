namespace Drover.Native.Controls;

/// <summary>The common surface for a bot's card, from its title through its actions and status.</summary>
internal sealed class CardFrame : Grid
{
    #region Private Fields

    private readonly Facet frame = new() { Role = FacetRole.Frame };

    private readonly StackPanel parts = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly FlowPanel header = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly TextBlock title = Styles.Text(null, "DvTextLabel");

    private readonly Badge state = new() { Kind = BadgeKind.Warn, Wraps = true };

    private readonly TextBlock detail = Styles.Text(null, "DvTextSecondary");

    private readonly StatusNote note = new();

    private readonly bool bare;

    private bool waiting;

    #endregion

    #region Constructors

    public CardFrame(bool bare)
    {
        this.bare = bare;
        title.TextWrapping = detail.TextWrapping = TextWrapping.Wrap;
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
        AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level2);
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
            frame.Padding = new(Tokens.Number("DvSpace4"), Tokens.Number("DvSpace3"), Tokens.Number("DvSpace4"), Tokens.Number("DvSpace4"));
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

    public void Show(string name, string heading, string? text, bool waitsForAnswer, string? noteText, NoteKind kind)
    {
        waiting = waitsForAnswer;
        title.Text = heading;
        state.Text = CardStates.Waiting;
        state.Visibility = waiting ? Visibility.Visible : Visibility.Collapsed;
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

    #endregion

    #region Private Methods

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Group);

    private void Paint()
    {
        frame.Fill = Tokens.Brush(this, "DvBg2");
        frame.Edge = Tokens.Brush(this, "DvLine");
    }

    #endregion
}
