namespace Drover.Native.Chat;

/// <summary>Shows the fields of a bot's form in order, including any typed alternative for a choice.</summary>
internal sealed class CardForm : StackPanel
{
    #region Private Fields

    private const string OtherChoice = "-1";

    private readonly CardViewModel model;

    private readonly List<Row> rows = [];

    #endregion

    #region Constructors

    public CardForm(FormSpec form, CardViewModel model, Func<Task> send)
    {
        this.model = model;
        Spacing = Tokens.Number("DvSpace3");
        foreach (var spec in form.Fields)
        {
            var label = spec.Required is true ? spec.Label : $"{spec.Label} (optional)";
            var field = new Field
            {
                Label = spec.Type is "choice" ? "Your answer" : label,
                Type = spec.Type is "number" ? "number" : "text",
                Placeholder = spec.Type is "date" ? "2026-12-31" : null,
            };

            Select? select = null;
            if (spec.Type is "choice")
            {
                var options = spec.Options ?? [];
                select = new()
                {
                    Label = label,
                    Options =
                    [
                        .. options.Select((option, index) => new SelectOption(index.ToString(System.Globalization.CultureInfo.InvariantCulture), option)),
                        new SelectOption(OtherChoice, "Something else"),
                    ],
                };
                var choice = select;
                var pair = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
                field.Visibility = Visibility.Collapsed;
                pair.Children.Add(choice);
                pair.Children.Add(field);
                Children.Add(pair);
                choice.RegisterPropertyChangedCallback(Select.ValueProperty, (_, _) =>
                {
                    var isOther = choice.Value == OtherChoice;
                    field.Visibility = isOther ? Visibility.Visible : Visibility.Collapsed;
                    model.SetValue(spec.Name, isOther ? field.Value : ChoiceValue(choice, options), isOther);
                    if (isOther)
                    {
                        Pieces.FocusWhenShown(field, field.TakeFocus);
                    }
                });
                field.KeyDown += (_, key) =>
                {
                    if (key.Key is VirtualKey.Escape && choice.Value == OtherChoice)
                    {
                        key.Handled = true;
                        choice.Value = string.Empty;
                        choice.TakeFocus();
                    }
                };
            }
            else
            {
                Children.Add(field);
            }

            var row = new Row(spec, field, select);
            rows.Add(row);
            field.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) =>
                model.SetValue(spec.Name, field.Value, select?.Value == OtherChoice));
            field.Submitted += async (_, _) =>
            {
                if (rows.LastOrDefault(item => item.Field.Visibility == Visibility.Visible) == row)
                {
                    await send();
                }
            };
        }
    }

    #endregion

    #region Public Methods

    public void Show(bool enabled)
    {
        foreach (var row in rows)
        {
            var error = model.FieldProblems.GetValueOrDefault(row.Spec.Name);
            row.Field.Disabled = !enabled;
            row.Field.Error = row.Field.Visibility == Visibility.Visible ? error : null;
            if (row.Select is { } select)
            {
                select.Disabled = !enabled;
                select.Error = row.Field.Visibility == Visibility.Collapsed ? error : null;
            }
        }
    }

    public void FocusFirstProblem()
    {
        if (rows.FirstOrDefault(row => model.FieldProblems.ContainsKey(row.Spec.Name)) is not { } first)
        {
            return;
        }

        if (first.Field.Visibility == Visibility.Visible)
        {
            Pieces.FocusWhenShown(first.Field, first.Field.TakeFocus);
        }
        else if (first.Select is { } select)
        {
            Pieces.FocusWhenShown(select, select.TakeFocus);
        }
    }

    public void ShowAnswer(StackPanel facts)
    {
        facts.Children.Clear();
        var values = model.Answer?.Values;
        foreach (var row in rows)
        {
            if (values?.TryGetValue(row.Spec.Name, out var value) is true)
            {
                var fact = Styles.Text($"{row.Spec.Label}: {value}", "DvTextSecondary");
                fact.TextWrapping = TextWrapping.Wrap;
                facts.Children.Add(fact);
            }
        }
    }

    #endregion

    #region Private Methods

    private static string ChoiceValue(Select select, IReadOnlyList<string> options) =>
        int.TryParse(select.Value, System.Globalization.CultureInfo.InvariantCulture, out var index) && index >= 0 && index < options.Count
            ? options[index] : string.Empty;

    private sealed record Row(CardField Spec, Field Field, Select? Select);

    #endregion
}
