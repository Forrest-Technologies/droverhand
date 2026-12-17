namespace Drover.Native.Controls;

/// <summary>
/// One line to search a list in: the search icon inside a framed pill and the words it asks for as its placeholder.
/// It has no label above it, so <see cref="Label"/> is what a screen reader reads. Every change of the text is
/// reported at once, with no wait and no submit. The input is the platform's own.
/// </summary>
public sealed class SearchBox : Grid
{
    #region Private Fields

    private readonly Facet frame = new() { Role = FacetRole.Control };

    private readonly Icon icon = new() { NameOfIcon = IconName.Search, VerticalAlignment = VerticalAlignment.Center };

    private readonly Grid line = new();

    private readonly TextBlock placeholder = Styles.Text(null);

    private TextBox input = new();

    private string label = string.Empty;

    private string id = string.Empty;

    private string reported = string.Empty;

    private bool focused;

    #endregion

    #region Constructors

    public SearchBox()
    {
        MinHeight = Targets.Minimum;
        var padding = Tokens.Number("DvSpace3");
        icon.Margin = new(padding, 0, 0, 0);

        placeholder.IsHitTestVisible = false;
        placeholder.VerticalAlignment = VerticalAlignment.Center;
        placeholder.TextTrimming = TextTrimming.CharacterEllipsis;
        placeholder.TextWrapping = TextWrapping.NoWrap;
        placeholder.Margin = new(padding, 0, padding, 0);
        AutomationProperties.SetAccessibilityView(placeholder, AccessibilityView.Raw);

        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        SetColumn(placeholder, 1);
        line.Children.Add(icon);
        frame.Children.Add(line);
        Children.Add(frame);

        BuildInput();
        Unloaded += (_, _) => BuildInput();
        this.WhenShownOrRethemed(Paint);
    }

    #endregion

    #region Properties

    /// <summary>Raised with every change of the text, as it is typed.</summary>
    public event EventHandler? ValueChanged;

    /// <summary>What the box asks for, such as "Search models". It is the placeholder and the accessible name.</summary>
    public string Label
    {
        get => label;
        set
        {
            label = value;
            placeholder.Text = value;
            AutomationProperties.SetName(input, value);
        }
    }

    /// <summary>What a screen check finds the input by. Empty when it has none.</summary>
    public string Id
    {
        get => id;
        set
        {
            id = value;
            AutomationProperties.SetAutomationId(input, value);
        }
    }

    /// <summary>The text in the box.</summary>
    public string Value
    {
        get => input.Text;
        set
        {
            if (input.Text != value)
            {
                input.Text = value;
            }
        }
    }

    /// <summary>True while the cursor is in the box.</summary>
    public bool HasFocus => focused;

    #endregion

    #region Public Methods

    /// <summary>Moves the cursor into the box, at the end of what is there.</summary>
    public void TakeFocus()
    {
        input.Focus(FocusState.Keyboard);
        input.SelectionStart = input.Text.Length;
    }

    /// <summary>Adds typed text at the end and puts the cursor there, for a key pressed while the list had the focus.</summary>
    public void Append(string text)
    {
        input.Text = $"{input.Text}{text}";
        TakeFocus();
    }

    #endregion

    #region Private Methods

    // A managed TextBox unloaded after scrolling can leave Uno's ScrollContentPresenter stranded off-screen
    // when cleared and reused inside a sheet or dialog. Replacing it on unload keeps every reopened search box
    // on a fresh scroll viewer.
    private void BuildInput()
    {
        var text = input.Text;
        focused = false;
        line.Children.Remove(input);
        line.Children.Remove(placeholder);

        var current = new TextBox
        {
            Template = Styles.Template("DvTextBoxTemplate"),
            FontFamily = Tokens.FontUi,
            FontSize = Tokens.Number("DvText14"),
            Padding = new(Tokens.Number("DvSpace2"), 0, Tokens.Number("DvSpace3"), 0),
            VerticalAlignment = VerticalAlignment.Center,
            VerticalContentAlignment = VerticalAlignment.Center,
            MinHeight = Targets.Minimum,
            UseSystemFocusVisuals = false,
            IsSpellCheckEnabled = false,
            Text = text,
        };
        current.GotFocus += (_, _) =>
        {
            if (ReferenceEquals(input, current))
            {
                SetFocused(true);
            }
        };
        current.StaysWherePressed();
        current.LostFocus += (_, _) =>
        {
            if (ReferenceEquals(input, current))
            {
                SetFocused(false);
            }
        };
        current.TextChanged += (_, _) =>
        {
            if (!ReferenceEquals(input, current))
            {
                return;
            }

            placeholder.Visibility = current.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
            if (reported != current.Text)
            {
                reported = current.Text;
                ValueChanged?.Invoke(this, EventArgs.Empty);
            }
        };

        input = current;
        reported = text;
        AutomationProperties.SetName(current, label);
        if (!string.IsNullOrEmpty(id))
        {
            AutomationProperties.SetAutomationId(current, id);
        }

        placeholder.Visibility = text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        SetColumn(current, 1);
        line.Children.Add(current);
        line.Children.Add(placeholder);
        Paint();
    }

    private void SetFocused(bool value)
    {
        focused = value;
        Paint();
    }

    private void Paint()
    {
        frame.Fill = Tokens.Brush(this, "DvBg0");
        frame.Edge = Tokens.Brush(this, focused ? Tokens.Focus : "DvLine");
        frame.Ring = focused && input.FocusState is FocusState.Keyboard ? Tokens.Brush(this, Tokens.Focus) : null;
        input.Foreground = Tokens.Brush(this, "DvText");
        placeholder.Foreground = Tokens.Brush(this, "DvText3");
        icon.ColorToken = "DvText3";
    }

    #endregion
}
