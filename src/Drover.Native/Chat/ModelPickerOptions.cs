namespace Drover.Native.Chat;

/// <summary>
/// What the highlighted model takes besides itself: its reasoning effort and, when it has one, its built-in web
/// search. Beside the list on a wide window it is a panel with the model's name over the connection's. On a phone it
/// is a strip under the search box, one line naming the model and each group's title over its choices as compact segments that wrap. Each
/// group is one choice group of its own, named for the model. A model with no options has none drawn.
/// </summary>
internal sealed class ModelPickerOptions : StackPanel
{
    #region Private Fields

    private readonly bool panel;

    private readonly Action<string> chooseEffort;

    private readonly Action<string> chooseWebSearch;

    private string signature = string.Empty;

    #endregion

    #region Constructors

    /// <param name="panel">True for the column beside the list, false for the strip under the search box.</param>
    /// <param name="chooseEffort">Called with the effort a press chose: the level, or empty for the model's default.</param>
    /// <param name="chooseWebSearch">Called with the web search mode a press chose.</param>
    public ModelPickerOptions(bool panel, Action<string> chooseEffort, Action<string> chooseWebSearch)
    {
        this.panel = panel;
        this.chooseEffort = chooseEffort;
        this.chooseWebSearch = chooseWebSearch;
        Spacing = Tokens.Number(panel ? "DvSpace2" : "DvSpace1");
        Padding = panel ? new(Tokens.Number("DvSpace3")) : new(0);

        // Named, so that it is a node of its own in the page's tree. The nodes of the groups inside are placed from it and
        // follow it when the line of matches above it comes and goes, which they would not if they were placed from the list.
        AutomationProperties.SetName(this, "Options");
    }

    #endregion

    #region Public Methods

    /// <summary>Draws the options of the highlighted model, or nothing when it has none. It draws again only when they changed.</summary>
    public void Show(ModelPickerViewModel model, string connection)
    {
        var entry = model.Highlighted;
        var efforts = model.EffortOptions;
        var webSearch = model.WebSearchOptions;
        var next = entry is null || !model.HasOptions
            ? string.Empty
            : string.Join('\u001f', entry.Key, connection, string.Join(',', efforts.Select(Mark)), string.Join(',', webSearch.Select(Mark)));
        if (next == signature)
        {
            return;
        }

        signature = next;
        Children.Clear();
        Visibility = next.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        if (entry is null || next.Length == 0)
        {
            return;
        }

        Children.Add(Heading(entry.Label, connection));
        if (efforts.Count > 0)
        {
            Children.Add(Group("Reasoning effort", entry.Label, efforts, chooseEffort));
        }

        if (webSearch.Count > 0)
        {
            Children.Add(Group("Built-in web search", entry.Label, webSearch, chooseWebSearch));
        }
    }

    /// <summary>Moves the focus to the choice in effect in the first group, for the key that goes in from the list. False when there is none.</summary>
    public bool TakeFocus()
    {
        var rows = Rows().ToList();
        var target = rows.FirstOrDefault(row => row.IsTaken) ?? rows.FirstOrDefault();
        return target?.Focus(FocusState.Keyboard) is true;
    }

    #endregion

    #region Private Methods

    private static string Mark(ModelPickerOption option) => $"{option.Value}={option.Checked}";

    private IEnumerable<OptionRow> Rows() => Children.OfType<StackPanel>().SelectMany(group => group.Children.OfType<ArrowKeyZone>())
        .SelectMany(zone => ((Panel)zone.Items!).Children.OfType<OptionRow>());

    // On a wide window the model and its connection head the panel. On a phone one line names the model.
    private UIElement Heading(string model, string connection)
    {
        var name = Styles.Text(model, "DvTextLabel");
        name.FontSize = Tokens.Number("DvText14");
        name.MaxLines = panel ? 2 : 1;
        name.TextTrimming = TextTrimming.CharacterEllipsis;
        ToolTipService.SetToolTip(name, model);
        name.Margin = new(0);
        AutomationProperties.SetHeadingLevel(name, AutomationHeadingLevel.Level3);
        if (!panel || connection.Length == 0)
        {
            return name;
        }

        var caption = Styles.Text(connection, "DvTextCaption");
        caption.TextWrapping = TextWrapping.NoWrap;
        caption.TextTrimming = TextTrimming.CharacterEllipsis;
        ToolTipService.SetToolTip(caption, connection);
        caption.Margin = new(0);
        return new StackPanel { Spacing = Tokens.Number("DvSpace1"), Children = { name, caption } };
    }

    private StackPanel Group(string title, string model, IReadOnlyList<ModelPickerOption> choices, Action<string> chosen)
    {
        Panel body = panel
            ? new StackPanel { Spacing = Tokens.Number("DvSpace1") }
            : new FlowPanel { Gap = Tokens.Number("DvSpace1") };
        foreach (var choice in choices)
        {
            var row = new OptionRow(choice.Label, panel) { IsTaken = choice.Checked };
            row.Click += (_, _) => chosen(choice.Value);
            body.Children.Add(row);
        }

        var zone = new ArrowKeyZone { Label = $"{title} for {model}", Items = body };
        var group = new StackPanel { Spacing = Tokens.Number("DvSpace1") };

        // Named like the panel around it, for the same reason: what is inside is placed from the nearest node above it.
        AutomationProperties.SetName(group, title);
        var heading = Pieces.PartTitle(title);
        heading.Margin = new(0);
        // The title is drawn at both sizes: a row of choices with no name says nothing about what it chooses.
        group.Children.Add(heading);
        group.Children.Add(zone);
        return group;
    }

    #endregion

    #region Nested Types

    // One choice: a full width line with a check in the panel, a compact segment on a phone. The one taken is marked by
    // surface and weight as well as the check, so it never shows by color alone.
    private sealed class OptionRow : PlainButton
    {
        #region Private Fields

        private readonly bool wide;

        private readonly Icon mark = new() { NameOfIcon = IconName.Check, VerticalAlignment = VerticalAlignment.Center };

        private bool taken;

        #endregion

        #region Constructors

        public OptionRow(string label, bool wide)
        {
            this.wide = wide;
            var words = new TextBlock
            {
                Text = label,
                FontFamily = Tokens.FontUi,
                FontSize = Tokens.Number(wide ? "DvText14" : "DvText13"),
                TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center,
            };
            var content = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
            content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            if (wide)
            {
                content.ColumnDefinitions.Add(new() { Width = new(Tokens.Number("DvIcon16")) });
                Grid.SetColumn(mark, 1);
                content.Children.Add(mark);
            }

            content.Children.Add(words);
            Content = content;
            HorizontalAlignment = wide ? HorizontalAlignment.Stretch : HorizontalAlignment.Left;
            HorizontalContentAlignment = wide ? HorizontalAlignment.Stretch : HorizontalAlignment.Center;
            Padding = Tokens.Space("DvSpace2", "DvSpace1");
            MinWidth = Targets.Minimum;
            RingInside = true;
            Radius = wide ? null : "DvRadiusControl";
            Line = wide ? null : "DvLine";
            AutomationProperties.SetName(this, label);
            ArrowKeyZone.SetIsItem(this, true);
            Apply();
        }

        #endregion

        #region Properties

        public bool IsTaken
        {
            get => taken;
            set
            {
                taken = value;
                Apply();
            }
        }

        #endregion

        #region Private Methods

        protected override AutomationPeer OnCreateAutomationPeer() => new ChoicePeer(this, taken);

        private void Apply()
        {
            mark.Visibility = taken ? Visibility.Visible : Visibility.Collapsed;
            Fill = taken ? "DvBg3" : null;
            Ink = taken ? "DvText" : "DvText2";
            if (!wide)
            {
                Line = taken ? "DvEdge" : "DvLine";
            }

            FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary[taken ? "DvWeightLabel" : "DvWeightBody"];
            AutomationProperties.SetItemStatus(this, taken ? "Selected" : string.Empty);
            if (Frame is not null)
            {
                Repaint();
            }
        }

        #endregion
    }

    #endregion
}
