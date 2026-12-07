namespace Drover.Native.Chat;

/// <summary>Draws the readonly parts of a bot's checklist or board as plain text and state marks.</summary>
internal static class CardDisplays
{
    #region Public Methods

    public static UIElement Checklist(ChecklistSpec card)
    {
        var checklist = new CardRows<CardItem>("CardChecklistRows", "Earlier items", "More items", ChecklistRow);
        AutomationProperties.SetAutomationId(checklist, "CardChecklist");
        checklist.Show(card.Items);
        return checklist;
    }

    public static UIElement Board(BoardSpec card)
    {
        var board = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        var figures = new Grid();
        AutomationProperties.SetAutomationId(board, "CardBoard");
        AutomationProperties.SetAutomationId(figures, "CardBoardFigures");
        var arranged = 0;
        var views = card.Figures.Select(Figure).ToArray();
        board.Children.Add(figures);

        void Fit()
        {
            var columns = board.XamlRoot is { Size.Width: >= 560 } ? 4 : 2;
            if (columns == arranged)
            {
                return;
            }

            arranged = columns;
            figures.ColumnDefinitions.Clear();
            figures.RowDefinitions.Clear();
            for (var index = 0; index < columns; index++)
            {
                figures.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            }

            for (var index = 0; index < views.Length; index++)
            {
                if (index % columns == 0)
                {
                    figures.RowDefinitions.Add(new() { Height = GridLength.Auto });
                }

                var view = views[index];
                var edge = Tokens.Number("DvBorder");
                view.BorderThickness = new(index % columns == 0 ? 0 : edge, index < columns ? 0 : edge, 0, 0);
                Grid.SetColumn(view, index % columns);
                Grid.SetRow(view, index / columns);
            }
        }

        foreach (var view in views)
        {
            figures.Children.Add(view);
        }

        Pieces.WhenPhoneOrNot(board, Fit);
        board.SizeChanged += (_, _) => Fit();
        if (card.States is { Count: > 0 })
        {
            var states = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
            AutomationProperties.SetAutomationId(states, "CardBoardStates");
            foreach (var state in card.States)
            {
                var (word, color) = BoardState(state.State);
                var pair = TwoColumns();
                pair.Children.Add(Words(state.Label, "DvText13", "DvText2"));
                Place(pair, Words(word, "DvText13", color), 1);
                states.Children.Add(pair);
            }

            board.Children.Add(states);
        }

        var at = 0;
        foreach (var row in card.Rows ?? [])
        {
            board.Children.Add(BoardRow(row, at++));
        }

        return board;
    }

    #endregion

    #region Private Methods

    private static Grid ChecklistRow(CardItem item)
    {
        var (icon, word, color) = item.State switch
        {
            "done" => (IconName.StateDone, "Done", "DvOk"),
            "doing" => (IconName.StateDoing, "Doing", "DvText2"),
            "failed" => (IconName.StateFailed, "Failed", "DvDanger"),
            _ => (IconName.StateToDo, "To do", "DvText2"),
        };
        var row = TwoColumns();
        row.ColumnDefinitions.Insert(0, new() { Width = GridLength.Auto });
        row.Padding = new(0, Tokens.Number("DvSpace1"), 0, Tokens.Number("DvSpace1"));
        row.Children.Add(new Icon { NameOfIcon = icon, ColorToken = color, VerticalAlignment = VerticalAlignment.Center });
        Place(row, Words(item.Label, "DvText14", "DvText"), 1);
        Place(row, Words(word, "DvText13", color), 2);
        AutomationProperties.SetName(row, $"{item.Label}, {word}");
        return row;
    }

    private static Border Figure(CardFigure figure)
    {
        var panel = new StackPanel();
        var value = Words(figure.Value, "DvText20", "DvText");
        value.FontFamily = ThemeTokens.Current.Type.MachineNumerals ? Tokens.FontMono : Tokens.FontUi;
        panel.Children.Add(value);
        panel.Children.Add(Words(figure.Label, "DvText13", "DvText2"));
        var spoken = $"{figure.Label}: {figure.Value}";
        if (figure.State is { } status)
        {
            var (word, color) = BoardState(status);
            panel.Children.Add(Words(word, "DvText13", color));
            spoken = $"{spoken}, {word}";
        }

        var border = new Border { Child = panel, Padding = Tokens.Space("DvSpace3", "DvSpace2") };
        AutomationProperties.SetName(border, spoken);
        border.WhenShownOrRethemed(() =>
        {
            border.BorderBrush = Tokens.Brush(border, "DvLine");
            value.FontFamily = ThemeTokens.Current.Type.MachineNumerals ? Tokens.FontMono : Tokens.FontUi;
        });
        return border;
    }

    private static Grid BoardRow(CardRow item, int index)
    {
        var row = TwoColumns();
        row.ColumnDefinitions[0].Width = new(3, GridUnitType.Star);
        row.ColumnDefinitions[1].Width = new(2, GridUnitType.Star);
        if (Uri.TryCreate(item.Link, UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps
            && address.UserInfo.Length == 0 && address.Host.Length > 0)
        {
            var label = new FlowPanel { Gap = Tokens.Number("DvSpace1") };
            var link = new Link { Text = item.Label, Address = address.AbsoluteUri, MinHeight = Targets.Minimum };
            AutomationProperties.SetName(link, $"{item.Label}, {address.IdnHost}");
            AutomationProperties.SetAutomationId(link, $"CardBoardLink{index}");
            label.Children.Add(link);
            label.Children.Add(Words($"({address.IdnHost})", "DvText12", "DvText3"));
            row.Children.Add(label);
        }
        else
        {
            row.Children.Add(Words(item.Label, "DvText13", "DvText2"));
        }

        if (item.Value is { Length: > 0 } value)
        {
            var label = Words(value, "DvText13", "DvText");
            label.TextAlignment = TextAlignment.Right;
            Place(row, label, 1);
        }

        return row;
    }

    private static Grid TwoColumns()
    {
        var grid = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
        grid.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        return grid;
    }

    private static void Place(Grid grid, FrameworkElement element, int column)
    {
        Grid.SetColumn(element, column);
        grid.Children.Add(element);
    }

    private static TextBlock Words(string words, string size, string color)
    {
        var text = Styles.Text(words, size);
        text.TextWrapping = TextWrapping.Wrap;
        text.WhenShownOrRethemed(() => text.Foreground = Tokens.Brush(text, color));
        return text;
    }

    private static (string Word, string Color) BoardState(string state) => state switch
    {
        "ok" => ("OK", "DvOk"),
        "attention" => ("Needs attention", "DvWarn"),
        "failed" => ("Failed", "DvDanger"),
        _ => ("Not known", "DvText2"),
    };

    #endregion
}
