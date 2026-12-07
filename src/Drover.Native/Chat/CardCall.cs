namespace Drover.Native.Chat;

/// <summary>A bot's quick replies or picker, wired into the conversation's normal send path.</summary>
internal sealed class CardCall : Grid
{
    #region Private Fields

    private readonly CardFrame frame;

    private readonly CardViewModel model;

    private readonly ChoiceList choices = new();

    private readonly Field other = new() { Label = "Your answer", Visibility = Visibility.Collapsed };

    private readonly Button send = new() { Content = "Send answer", Kind = ButtonKind.Primary };

    private readonly Button retry = new() { Content = "Try again", Kind = ButtonKind.Quiet };

    private readonly Button earlier = new() { Content = "Earlier replies", Kind = ButtonKind.Quiet };

    private readonly Button later = new() { Content = "More replies", Kind = ButtonKind.Quiet };

    private readonly ListWindow<int> quickReplies = new(ReplyKey) { Page = 30, Most = 30, Step = 15 };

    private readonly FocusLine answer = new();

    private readonly CardForm? form;

    private readonly StackPanel formAnswer = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly StackPanel facts = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly StackPanel picker = new() { Spacing = Tokens.Number("DvSpace3") };

    private readonly TextBlock fallback = Styles.Text(null, "DvTextSecondary");

    private string botName = string.Empty;

    private string? inputProblem;

    private bool focusAnswer;

    private bool wasOtherOpen;

    #endregion

    #region Constructors

    public CardCall(ToolCard tool)
    {
        CallId = tool.Id;
        model = new(tool, posted => Send?.Invoke(posted) ?? Task.FromResult<string?>("This conversation is read only."));
        frame = new CardFrame(model.Card is RepliesSpec);
        Children.Add(frame);
        fallback.TextWrapping = TextWrapping.Wrap;
        other.Margin = new(Tokens.Number("DvSpace5"), 0, 0, 0);

        switch (model.Card)
        {
            case RepliesSpec replies:
                BuildQuickReplies(replies);
                break;
            case ChoicesSpec options:
                choices.SetChoices(options.Title, options.Choices, options.Multiple ?? false);
                choices.Chosen += Choose;
                other.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) => ChangeOtherText());
                other.Submitted += async (_, _) => await Post();
                other.KeyDown += (_, key) => Back(key);
                picker.Children.Add(choices);
                picker.Children.Add(other);
                frame.Body.Content = picker;
                AddSendActions();
                break;
            case FormSpec spec:
                form = new CardForm(spec, model, Post);
                formAnswer.Children.Add(answer);
                formAnswer.Children.Add(facts);
                AddSendActions();
                break;
            case ChecklistSpec checklist:
                frame.Body.Content = CardDisplays.Checklist(checklist);
                break;
            case TableSpec table:
                frame.Body.Content = new CardTable(table);
                break;
            case BoardSpec board:
                frame.Body.Content = CardDisplays.Board(board);
                break;
            default:
                fallback.Text = model.Card.Fallback;
                frame.Body.Content = fallback;
                break;
        }

        model.PropertyChanged += (_, _) => Draw();
        Draw();
    }

    #endregion

    #region Properties

    /// <summary>The call this card shows, independent of the key that keeps its control alive.</summary>
    public Guid CallId { get; }

    public Func<CardAnswer, Task<string?>>? Send { get; set; }

    #endregion

    #region Public Methods

    public void Show(ToolCard card, string author)
    {
        botName = author;
        model.Show(card);
    }

    /// <summary>Gives an answered card the focus after its quote was pressed.</summary>
    public void TakeFocus() => answer.TakeFocus();

    #endregion

    #region Private Methods

    private void AddSendActions()
    {
        send.Click += async (_, _) => await Post();
        retry.Click += async (_, _) => await Post();
        frame.Actions.Children.Add(send);
        frame.Actions.Children.Add(retry);
    }

    private void BuildQuickReplies(RepliesSpec replies)
    {
        frame.Actions.Children.Add(earlier);
        frame.Actions.Children.Add(later);
        earlier.Click += (_, _) =>
        {
            quickReplies.ShowEarlier();
            DrawQuickReplies(replies);
        };
        later.Click += (_, _) =>
        {
            quickReplies.ShowLater();
            DrawQuickReplies(replies);
        };
        quickReplies.Show([.. Enumerable.Range(0, replies.Replies.Count)]);
        quickReplies.Reach(ReplyKey(0));
        DrawQuickReplies(replies);
    }

    private void DrawQuickReplies(RepliesSpec replies)
    {
        earlier.Visibility = quickReplies.Earlier > 0 ? Visibility.Visible : Visibility.Collapsed;
        later.Visibility = quickReplies.Later > 0 ? Visibility.Visible : Visibility.Collapsed;
        Keyed.Sync(frame.Actions, quickReplies.Shown, ReplyKey, index =>
        {
            var label = replies.Replies[index];
            var button = new Button { Content = label, Kind = ButtonKind.Quiet };
            AutomationProperties.SetName(button, label);
            AutomationProperties.SetFullDescription(button, $"Sends \"{label}\" as your message.");
            button.Click += async (_, _) => await model.Reply(index);
            return button;
        }, (button, _) => button.IsEnabled = model.CanAnswer, start: 1, tail: 1);
    }

    private static string ReplyKey(int index) => index.ToString(System.Globalization.CultureInfo.InvariantCulture);

    private void Choose(int index)
    {
        inputProblem = null;
        other.Error = null;
        if (model.Card is ChoicesSpec options && index == options.Choices.Count)
        {
            if (options.Multiple is true && model.OtherOpen)
            {
                model.Back();
            }
            else
            {
                model.OpenSomethingElse();
            }
        }
        else
        {
            model.Choose(index);
        }
    }

    private void ChangeOtherText()
    {
        other.Error = null;
        model.OtherText = other.Value;
    }

    private void Back(KeyRoutedEventArgs key)
    {
        if (key.Key == VirtualKey.Escape && model.OtherOpen && model.CanAnswer)
        {
            key.Handled = true;
            model.Back();
            choices.FocusOther();
        }
    }

    private async Task Post()
    {
        if (!model.CanSend)
        {
            if (model.OtherOpen)
            {
                other.Error = "Write your answer first.";
            }
            else
            {
                inputProblem = "Choose an answer first.";
                Draw();
            }

            return;
        }

        inputProblem = null;
        focusAnswer = true;
        await model.Send();
        if (model.FieldProblems.Count > 0 && form is not null)
        {
            focusAnswer = false;
            form.FocusFirstProblem();
        }
        else if (model.State is CardState.Failed)
        {
            focusAnswer = false;
            Pieces.FocusWhenShown(send, send.TakeFocus);
        }
    }

    private void Draw()
    {
        var isPicker = model.Card is ChoicesSpec;
        var isQuick = model.Card is RepliesSpec;
        var answered = model.State is CardState.Answered or CardState.AnsweredElsewhere or CardState.AnsweredBySomeoneElse;
        var sends = model.CanAnswer && (isPicker || isQuick || form is not null);
        var note = answered && model.State is not CardState.AnsweredElsewhere
            ? null
            : model.State == CardState.Waiting ? inputProblem : model.Note;
        var name = model.Card switch
        {
            RepliesSpec => $"Quick replies from {botName}",
            ChoicesSpec => $"Question from {botName}",
            FormSpec => $"Form from {botName}",
            ChecklistSpec => $"Checklist from {botName}",
            TableSpec => $"Table from {botName}",
            BoardSpec => $"Board from {botName}",
            _ => $"Card from {botName}",
        };

        frame.Show(name, model.Card.Title, model.Card.Text, (isPicker || form is not null) && model.State == CardState.Waiting,
            note, model.State is CardState.Failed ? NoteKind.Danger : NoteKind.Info);
        frame.Actions.Visibility = sends || model.Sending ? Visibility.Visible : Visibility.Collapsed;

        if (isPicker || form is not null)
        {
            DrawAnswerable(answered, sends);
        }
        else if (isQuick)
        {
            foreach (var button in frame.Actions.Children.OfType<Button>())
            {
                button.IsEnabled = model.CanAnswer;
            }
        }
    }

    private void DrawAnswerable(bool answered, bool sends)
    {
        if (answered)
        {
            answer.Say(model.AnsweredWords ?? string.Empty);
            form?.ShowAnswer(facts);
            frame.Body.Content = form is not null ? formAnswer : answer;
            if (focusAnswer)
            {
                focusAnswer = false;
                Pieces.FocusWhenShown(answer, answer.TakeFocus);
            }

            return;
        }

        frame.Body.Content = form is not null ? form : picker;
        send.IsEnabled = sends;
        send.Kind = sends ? ButtonKind.Primary : ButtonKind.Quiet;
        retry.Visibility = model.State is CardState.Failed ? Visibility.Visible : Visibility.Collapsed;
        AutomationProperties.SetFullDescription(send, model.Card.Title);
        if (form is not null)
        {
            form.Show(sends);
            return;
        }

        choices.Selected(model.Selected, model.OtherOpen, !sends);
        other.Visibility = model.OtherOpen ? Visibility.Visible : Visibility.Collapsed;
        other.Disabled = !sends;
        if (model.OtherOpen && !wasOtherOpen)
        {
            Pieces.FocusWhenShown(other, other.TakeFocus);
        }

        wasOtherOpen = model.OtherOpen;
    }

    #endregion
}
