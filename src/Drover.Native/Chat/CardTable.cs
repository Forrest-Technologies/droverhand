namespace Drover.Native.Chat;

/// <summary>A bot's sortable table. The header stays in place while a bounded set of rows is drawn.</summary>
internal sealed class CardTable : StackPanel
{
    #region Private Fields

    private const double ColumnWidth = 120;

    private readonly TableSpec card;

    private readonly CardRows<IReadOnlyList<string>> rows;

    private readonly Grid header;

    private readonly List<PlainButton> sortButtons = [];

    private readonly bool[] numbers;

    private readonly Button copy = new() { Content = "Copy table", Kind = ButtonKind.Quiet };

    private IReadOnlyList<IReadOnlyList<string>> ordered;

    private int column = -1;

    private CardSort sort;

    #endregion

    #region Constructors

    public CardTable(TableSpec card)
    {
        this.card = card;
        ordered = card.Rows;
        numbers = [.. card.Columns.Select((_, index) =>
        {
            var values = card.Rows.Select(row => At(row, index)).Where(value => value.Length > 0);
            return values.All(value => double.TryParse(value, System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out var number) && double.IsFinite(number));
        })];

        Spacing = Tokens.Number("DvSpace2");
        header = Columns();
        for (var index = 0; index < card.Columns.Count; index++)
        {
            var selected = index;
            var button = new PlainButton
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                MinHeight = Targets.Minimum,
                RingInside = true,
            };
            button.Click += (_, _) => Sort(selected);
            AutomationProperties.SetAutomationId(button, $"CardTableSort{index}");
            sortButtons.Add(button);
            Grid.SetColumn(button, index);
            header.Children.Add(button);
        }

        rows = new CardRows<IReadOnlyList<string>>("CardTableRows", "Earlier rows", "More rows", DrawRow);
        var table = new StackPanel();
        table.Children.Add(header);
        table.Children.Add(rows);
        var scroll = new ScrollViewer
        {
            Content = table,
            HorizontalScrollMode = ScrollMode.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollMode = ScrollMode.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
        };
        AutomationProperties.SetName(scroll, $"Table from the bot, {card.Title}");
        AutomationProperties.SetAutomationId(scroll, "CardTableScroll");
        AutomationProperties.SetAutomationId(this, "CardTable");
        Children.Add(scroll);
        copy.HorizontalAlignment = HorizontalAlignment.Left;
        copy.Click += (_, _) =>
        {
            var all = ordered.Prepend(card.Columns);
            var copied = Clipboards.Write<CardTable>(string.Join('\n', all.Select(row => string.Join('\t', row))));
            copy.Content = copied ? "Table copied" : "Copy failed. Try again";
        };
        Children.Add(copy);
        DrawHeader();
        rows.Show(ordered);
    }

    #endregion

    #region Private Methods

    private void Sort(int selected)
    {
        sort = (column == selected, sort) switch
        {
            (true, CardSort.Ascending) => CardSort.Descending,
            (true, CardSort.Descending) => CardSort.Original,
            _ => CardSort.Ascending,
        };
        column = selected;
        ordered = CardTables.Sorted(card, selected, sort);
        copy.Content = "Copy table";
        DrawHeader();
        rows.Show(ordered);
    }

    private void DrawHeader()
    {
        for (var index = 0; index < sortButtons.Count; index++)
        {
            var button = sortButtons[index];
            var name = card.Columns[index];
            var body = new StackPanel();
            body.Children.Add(Text(name, numeric: false));
            var status = index == column ? sort switch
            {
                CardSort.Ascending => "Sorted up",
                CardSort.Descending => "Sorted down",
                _ => null,
            } : null;

            if (status is not null)
            {
                var indicator = new FlowPanel { Gap = Tokens.Number("DvSpace1") };
                indicator.Children.Add(new Icon { NameOfIcon = sort is CardSort.Ascending ? IconName.ChevronUp : IconName.ChevronDown });
                indicator.Children.Add(Text(status, numeric: false, size: "DvText12"));
                body.Children.Add(indicator);
            }

            button.Content = body;
            AutomationProperties.SetName(button, $"Sort by {name}");
            AutomationProperties.SetItemStatus(button, status ?? string.Empty);
            AutomationProperties.SetFullDescription(button, status ?? string.Empty);
        }
    }

    private Border DrawRow(IReadOnlyList<string> values)
    {
        var row = Columns();
        for (var index = 0; index < card.Columns.Count; index++)
        {
            var value = At(values, index);
            if (value.Length == 0)
            {
                continue;
            }

            var text = Text(value, numbers[index]);
            AutomationProperties.SetName(text, $"{card.Columns[index]}: {value}");
            Grid.SetColumn(text, index);
            row.Children.Add(text);
        }

        var line = new Border
        {
            Child = row,
            BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0),
            Padding = Tokens.Space("DvSpace1", "DvSpace1"),
        };
        line.WhenShownOrRethemed(() => line.BorderBrush = Tokens.Brush(line, "DvLine"));
        return line;
    }

    private Grid Columns()
    {
        var grid = new Grid { ColumnSpacing = Tokens.Number("DvSpace3") };
        for (var index = 0; index < card.Columns.Count; index++)
        {
            grid.ColumnDefinitions.Add(new() { Width = new(ColumnWidth) });
        }

        return grid;
    }

    private static TextBlock Text(string value, bool numeric, string size = "DvText14")
    {
        var text = Styles.Text(value, size);
        text.TextWrapping = TextWrapping.Wrap;
        text.TextAlignment = numeric ? TextAlignment.Right : TextAlignment.Left;
        return text;
    }

    private static string At(IReadOnlyList<string> row, int index) => index < row.Count ? row[index] : string.Empty;

    #endregion
}
