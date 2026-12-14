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

    private readonly TextBox input = new() { Template = Styles.Template("DvTextBoxTemplate") };

    private readonly TextBlock placeholder = Styles.Text(null);

    private string label = string.Empty;

    private bool focused;

    #endregion

    #region Constructors

    public SearchBox()
    {
        MinHeight = Targets.Minimum;
        var padding = Tokens.Number("DvSpace3");
        icon.Margin = new(padding, 0, 0, 0);

        input.FontFamily = Tokens.FontUi;
        input.FontSize = Tokens.Number("DvText14");
        input.Padding = new(Tokens.Number("DvSpace2"), 0, padding, 0);
        input.VerticalAlignment = VerticalAlignment.Center;
        input.VerticalContentAlignment = VerticalAlignment.Center;
        input.MinHeight = Targets.Minimum;
        input.UseSystemFocusVisuals = false;
        input.IsSpellCheckEnabled = false;
        input.GotFocus += (_, _) => SetFocused(true);
        input.StaysWherePressed();
        input.LostFocus += (_, _) => SetFocused(false);
        input.TextChanged += (_, _) =>
        {
            placeholder.Visibility = input.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
            ValueChanged?.Invoke(this, EventArgs.Empty);
        };

        placeholder.IsHitTestVisible = false;
        placeholder.VerticalAlignment = VerticalAlignment.Center;
        placeholder.TextTrimming = TextTrimming.CharacterEllipsis;
        placeholder.TextWrapping = TextWrapping.NoWrap;
        AutomationProperties.SetAccessibilityView(placeholder, AccessibilityView.Raw);

        var line = new Grid();
        line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        SetColumn(input, 1);
        SetColumn(placeholder, 1);
        placeholder.Margin = new(padding, 0, padding, 0);
        line.Children.Add(icon);
        line.Children.Add(input);
        line.Children.Add(placeholder);
        frame.Children.Add(line);
        Children.Add(frame);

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
        get => AutomationProperties.GetAutomationId(input);
        set => AutomationProperties.SetAutomationId(input, value);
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
