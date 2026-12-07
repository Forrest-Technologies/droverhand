namespace Drover.Ui.Chat;

/// <summary>The local draft and send state of a card in the conversation.</summary>
public sealed class CardViewModel(ToolCard tool, Func<CardAnswer, Task<string?>> send) : ObservableObject
{
    #region Private Fields

    private readonly List<int> selected = [];

    private readonly Dictionary<string, string> values = [];

    private readonly Dictionary<string, string> fieldProblems = [];

    private readonly HashSet<string> otherFields = [];

    private ToolCard shown = tool;

    private CardAnswer? sent;

    private bool answeredElsewhere;

    private string otherText = string.Empty;

    #endregion

    #region Properties

    public CardSpec Card => shown.Card!;

    public CardState State => Sending ? CardState.Sending
        : Problem is not null ? CardState.Failed
        : answeredElsewhere ? CardState.AnsweredElsewhere
        : sent is not null ? CardState.Answered
        : shown.CardStatus?.State ?? CardState.ReadOnly;

    public string? Note => State switch
    {
        CardState.Sending => CardStates.Sending,
        CardState.Failed => CardStates.Failed(Problem!),
        CardState.AnsweredElsewhere => CardStates.AnsweredElsewhere,
        CardState.Answered when sent is { } answer => CardStates.ChosenWords(Card, answer),
        _ => shown.CardStatus?.Note,
    };

    public CardAnswer? Answer => shown.CardStatus?.Answer ?? sent;

    public string? AnsweredWords => shown.CardStatus?.Answer is { } answer
        ? shown.CardStatus.Note ?? CardStates.ChosenWords(Card, answer)
        : sent is { } local ? CardStates.ChosenWords(Card, local) : null;

    public IReadOnlyList<int> Selected => selected;

    public bool OtherOpen { get; private set; }

    public string OtherText
    {
        get => otherText;
        set => SetProperty(ref otherText, value);
    }

    public IReadOnlyDictionary<string, string> Values => values;

    public IReadOnlyDictionary<string, string> FieldProblems => fieldProblems;

    public bool Sending { get; private set; }

    public string? Problem { get; private set; }

    public bool CanAnswer => State is CardState.Waiting or CardState.Failed && Card is RepliesSpec or ChoicesSpec or FormSpec;

    public bool CanSend => CanAnswer && (Card is FormSpec
        || Card is ChoicesSpec && (OtherOpen ? !string.IsNullOrWhiteSpace(OtherText) : selected.Count > 0));

    #endregion

    #region Public Methods

    public void Show(ToolCard updated)
    {
        if (shown.CardStatus?.State is CardState.Waiting && updated.CardStatus?.State is CardState.Answered && sent is null && !Sending)
        {
            answeredElsewhere = true;
        }

        shown = updated;
        if (updated.CardStatus?.State is not (CardState.Waiting or CardState.Failed))
        {
            Problem = null;
        }

        Changed();
    }

    public void Choose(int index)
    {
        if (!CanAnswer || Card is not ChoicesSpec choices || index < 0 || index >= choices.Choices.Count)
        {
            return;
        }

        if (choices.Multiple is not true)
        {
            selected.Clear();
            OtherOpen = false;
        }

        if (!selected.Remove(index))
        {
            selected.Add(index);
        }

        Changed();
    }

    public void OpenSomethingElse()
    {
        if (!CanAnswer || Card is not ChoicesSpec choices)
        {
            return;
        }

        if (choices.Multiple is not true)
        {
            selected.Clear();
        }

        OtherOpen = true;
        Changed();
    }

    public void Back()
    {
        OtherOpen = false;
        Changed();
    }

    public void SetValue(string field, string value, bool somethingElse = false)
    {
        if (!CanAnswer || Card is not FormSpec form || form.Fields.FirstOrDefault(candidate => candidate.Name == field) is not { } spec)
        {
            return;
        }

        values[field] = value;
        var showRequired = fieldProblems.Remove(field);
        if (somethingElse)
        {
            otherFields.Add(field);
        }
        else
        {
            otherFields.Remove(field);
        }

        if (FieldProblem(spec, value, showRequired) is { } issue)
        {
            fieldProblems[field] = issue;
        }

        Changed();
    }

    public Task Reply(int index) => CanAnswer && Card is RepliesSpec replies && index >= 0 && index < replies.Replies.Count
        ? Post(new CardAnswer(shown.Id, Choices: [index]))
        : Task.CompletedTask;

    public Task Send()
    {
        if (!CanSend)
        {
            return Task.CompletedTask;
        }

        return Card switch
        {
            ChoicesSpec => Post(new CardAnswer(shown.Id, [.. selected], OtherOpen ? OtherText : null)),
            FormSpec form => SendForm(form),
            _ => Task.CompletedTask,
        };
    }

    #endregion

    #region Private Methods

    private Task SendForm(FormSpec form)
    {
        fieldProblems.Clear();
        foreach (var field in form.Fields)
        {
            if (FieldProblem(field, values.GetValueOrDefault(field.Name), showRequired: true) is { } issue)
            {
                fieldProblems[field.Name] = issue;
            }
        }

        if (fieldProblems.Count > 0)
        {
            Changed();
            return Task.CompletedTask;
        }

        return Post(new CardAnswer(
            shown.Id,
            Values: values.Where(pair => !string.IsNullOrWhiteSpace(pair.Value)).ToDictionary(),
            OtherFields: otherFields.Count > 0 ? [.. otherFields.Where(field => !string.IsNullOrWhiteSpace(values[field]))] : null));
    }

    private string? FieldProblem(CardField field, string? value, bool showRequired)
    {
        if (string.IsNullOrWhiteSpace(value))
        {
            return showRequired && field.Required is true ? $"{field.Label} is needed." : null;
        }

        if (value.Any(char.IsControl))
        {
            return $"{field.Label} needs one line of text.";
        }

        return field.Type switch
        {
            "number" => NumberProblem(field, value),
            "date" when !DateOnly.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _) =>
                $"{field.Label} is a date such as 2026-12-31.",
            "choice" when !otherFields.Contains(field.Name) && field.Options?.Contains(value, StringComparer.Ordinal) is not true =>
                $"Choose an option for {field.Label}.",
            _ => null,
        };
    }

    private static string? NumberProblem(CardField field, string value)
    {
        if (!double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var number) || !double.IsFinite(number))
        {
            return $"{field.Label} needs a number.";
        }

        return (field.Min, field.Max) switch
        {
            ({ } min, { } max) when number < min || number > max =>
                FormattableString.Invariant($"{field.Label} is between {min} and {max}."),
            ({ } min, _) when number < min => FormattableString.Invariant($"{field.Label} is at least {min}."),
            (_, { } max) when number > max => FormattableString.Invariant($"{field.Label} is at most {max}."),
            _ => null,
        };
    }

    private async Task Post(CardAnswer answer)
    {
        Sending = true;
        Problem = null;
        Changed();
        try
        {
            var refusal = await send(answer);
            if (refusal is null)
            {
                sent = answer;
            }
            else if (shown.CardStatus?.State is CardState.Waiting or CardState.Failed)
            {
                Problem = refusal;
            }
            else if (shown.CardStatus?.State is CardState.Answered)
            {
                answeredElsewhere = true;
            }
        }
        finally
        {
            Sending = false;
            Changed();
        }
    }

    private void Changed() => OnPropertyChanged(string.Empty);

    #endregion
}
