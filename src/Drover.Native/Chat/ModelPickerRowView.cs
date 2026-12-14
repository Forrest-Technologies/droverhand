namespace Drover.Native.Chat;

/// <summary>
/// One model line of the picker: the name with the small provider label after it when it fits and under it when it
/// does not, a check on the current model, and the star at the end. The line that chooses and the star are two
/// buttons side by side, because a button holds no other button. Only the highlighted line is a tab stop, so Tab
/// goes from the search box to the list and from the list to that line's star.
/// </summary>
internal sealed class ModelPickerRowView : Grid
{
    #region Private Fields

    // A long model name takes two lines at most and ends in an ellipsis; the accessible name keeps all of it.
    private readonly TextBlock name = new()
    {
        TextWrapping = TextWrapping.Wrap,
        MaxLines = 2,
        TextTrimming = TextTrimming.CharacterEllipsis,
        VerticalAlignment = VerticalAlignment.Center,
    };

    private readonly TextBlock provider = Styles.Text(null, "DvTextSecondary");

    private readonly Icon check = new() { NameOfIcon = IconName.Check, VerticalAlignment = VerticalAlignment.Center };

    private readonly LineButton choose;

    private readonly IconButton star = new() { Icon = IconName.Star, Label = "Add to favorites" };

    #endregion

    #region Constructors

    public ModelPickerRowView(bool touch)
    {
        var height = Tokens.Number(touch ? "DvTargetTouch" : "DvTargetPointer");
        name.FontFamily = Tokens.FontUi;
        name.FontSize = Tokens.Number("DvText14");
        provider.FontSize = Tokens.Number("DvText12");
        provider.LineHeight = Tokens.Number("DvLine12");
        provider.VerticalAlignment = VerticalAlignment.Center;
        provider.TextTrimming = TextTrimming.CharacterEllipsis;
        provider.TextWrapping = TextWrapping.NoWrap;
        provider.Margin = new(0);
        name.Margin = new(0);

        var words = new FlowPanel { Gap = Tokens.Number("DvSpace1"), VerticalAlignment = VerticalAlignment.Center };
        words.Children.Add(name);
        words.Children.Add(provider);

        var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace1") };
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new() { Width = new(Tokens.Number("DvIcon16")) });
        SetColumn(check, 1);
        content.Children.Add(words);
        content.Children.Add(check);

        choose = new()
        {
            Content = content,
            MinHeight = height,
            HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Stretch,
            Padding = Tokens.Space("DvSpace2", "DvSpace1"),
            RingInside = true,
            Radius = null,
        };
        choose.Click += (_, _) => Chosen?.Invoke(this);

        star.Width = star.Height = height;
        star.RingInside = true;
        star.Radius = null;
        star.Click += (_, _) => Starred?.Invoke(this);

        ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(star, 1);
        Children.Add(choose);
        Children.Add(star);
    }

    #endregion

    #region Properties

    /// <summary>The line was chosen with a press, or with Enter.</summary>
    public event Action<ModelPickerRowView>? Chosen;

    /// <summary>The star was pressed.</summary>
    public event Action<ModelPickerRowView>? Starred;

    /// <summary>What the line shows now.</summary>
    public ModelPickerEntry? Entry { get; private set; }

    /// <summary>The button that chooses, which takes the focus when the keyboard stands on this line.</summary>
    public PlainButton Button => choose;

    #endregion

    #region Public Methods

    /// <summary>
    /// The name of the connection a line belongs to, for its accessible name and the options panel: the section's own
    /// name in a connection's section, and the provider label the line carries in Favorites and Recent models.
    /// </summary>
    public static string ConnectionOf(ModelPickerEntry entry, IReadOnlyDictionary<string, ModelPickerSection> sections) =>
        sections.TryGetValue(entry.SectionKey, out var section) && section.Kind is ModelPickerSectionKind.Connection
            ? section.Name
            : entry.Provider ?? string.Empty;

    /// <summary>
    /// Shows the entry. A search narrowed to one connection already names it above the results.
    /// Always keep it in the accessible name, and on the line when there are several connections.
    /// </summary>
    public void Show(ModelPickerEntry entry, IReadOnlyDictionary<string, ModelPickerSection> sections, bool highlighted)
    {
        var connection = ConnectionOf(entry, sections);
        Entry = entry;
        name.Text = entry.Label;
        provider.Text = entry.Provider ?? string.Empty;
        var repeated = sections.Count == 1 && entry.Provider == connection;
        provider.Visibility = repeated || string.IsNullOrEmpty(entry.Provider) ? Visibility.Collapsed : Visibility.Visible;
        check.Visibility = entry.Current ? Visibility.Visible : Visibility.Collapsed;
        choose.Raise(highlighted);
        choose.IsTabStop = highlighted;
        star.IsTabStop = highlighted;

        // The line is a group of its own, named for the model: a browser places the buttons in a line with no node of its
        // own as if the line had not moved, so every line of a list would keep the place of the first (see SemanticTree).
        AutomationProperties.SetName(this, entry.Label);
        AutomationProperties.SetName(choose, connection.Length == 0 ? entry.Label : $"{entry.Label}, {connection}");
        AutomationProperties.SetItemStatus(choose, string.Join(", ", new[] { entry.Current ? "Current model" : null, entry.Favorite ? "Favorite" : null }.OfType<string>()));

        var canStar = entry.Model is not null;
        star.Visibility = canStar ? Visibility.Visible : Visibility.Collapsed;
        if (canStar)
        {
            star.Icon = entry.Favorite ? IconName.StarFilled : IconName.Star;
            star.Label = entry.Favorite ? $"Remove {entry.Label} from favorites" : $"Add {entry.Label} to favorites";
            star.Pressed = entry.Favorite;
        }
    }

    #endregion

    #region Nested Types

    // The line that chooses. A line is made once and shown again for other models, so its surface is drawn again when
    // the keyboard moves on to it or away from it.
    private sealed class LineButton : PlainButton
    {
        #region Public Methods

        /// <summary>Raises the surface of the line the keyboard stands on, and lowers it again for any other.</summary>
        public void Raise(bool highlighted)
        {
            var fill = highlighted ? "DvBg3" : null;
            if (Fill == fill)
            {
                return;
            }

            Fill = fill;
            Repaint();
        }

        #endregion
    }

    #endregion
}
