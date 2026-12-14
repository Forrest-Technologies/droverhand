namespace Drover.Native.Pages;

/// <summary>
/// The bot editor's one control for its model: a framed line like the editor's other choices, with the model and its
/// effort as the model picker words them and the connection's name after it in caption size. Pressing it opens the
/// picker, where the connection, the model, the effort and the web search are chosen together.
/// </summary>
internal sealed class ModelTrigger : StackPanel
{
    #region Private Fields

    private const string NothingChosen = "Choose a model";

    private readonly TextBlock chip = new()
    {
        FontFamily = Tokens.FontUi,
        FontSize = Tokens.Number("DvText14"),
        TextWrapping = TextWrapping.Wrap,
        TextTrimming = TextTrimming.CharacterEllipsis,
        MaxLines = 2,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly TextBlock connection = Styles.Text(null, "DvTextCaption");

    private readonly FacetLink button = new()
    {
        Role = AutomationControlType.Button,
        Fill = "DvBg0",
        HoverFill = "DvBg0",
        Edge = "DvEdge",
        HoverEdge = "DvText2",
        Ink = "DvText",
        Padding = Tokens.Space("DvSpace3", "DvSpace1"),
    };

    #endregion

    #region Constructors

    public ModelTrigger()
    {
        Spacing = Tokens.Number("DvSpace1");

        // Named, so that it is a node of its own in the page's tree. The nodes of what is inside are placed from it, and
        // they follow it when the section opens and moves it, which they would not if they were placed from the section.
        AutomationProperties.SetName(this, $"{ModelSectionViewModel.ModelLabel} choice");
        connection.Margin = new(0);
        connection.TextWrapping = TextWrapping.NoWrap;
        connection.TextTrimming = TextTrimming.CharacterEllipsis;
        connection.VerticalAlignment = VerticalAlignment.Center;

        var words = new FlowPanel { Gap = Tokens.Number("DvSpace2"), VerticalAlignment = VerticalAlignment.Center };
        words.Children.Add(chip);
        words.Children.Add(connection);
        var expand = new Icon { NameOfIcon = IconName.ChevronDown, VerticalAlignment = VerticalAlignment.Center };

        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Grid.SetColumn(expand, 1);
        content.Children.Add(words);
        content.Children.Add(expand);
        button.Content = content;

        Children.Add(BotParts.ChoiceLabel(ModelSectionViewModel.ModelLabel));
        Children.Add(button);
    }

    #endregion

    #region Properties

    /// <summary>The control that opens the picker, which is what the picker returns the focus to.</summary>
    public Control Button => button;

    /// <summary>Raised when the person presses it.</summary>
    public event RoutedEventHandler Click
    {
        add => button.Click += value;
        remove => button.Click -= value;
    }

    #endregion

    #region Public Methods

    /// <summary>Shows the model with its effort and the connection it is on. Empty words say nothing is chosen.</summary>
    public void Show(string modelWithEffort, string connectionName)
    {
        var chosen = modelWithEffort.Length > 0;
        chip.Text = chosen ? modelWithEffort : NothingChosen;
        connection.Text = connectionName;
        connection.Visibility = connectionName.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        AutomationProperties.SetName(
            button,
            $"{ModelSectionViewModel.ModelLabel}: {string.Join(", ", new[] { chosen ? modelWithEffort : NothingChosen, connectionName }.Where(part => part.Length > 0))}");
        button.Refresh();
    }

    #endregion
}
