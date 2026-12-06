namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class CardViewModelTests
{
    #region Public Methods

    [Fact]
    public void Choosing_a_row_never_sends()
    {
        var calls = 0;
        var picker = CardFixtures.Picker(_ =>
        {
            calls++;
            return Task.FromResult<string?>(null);
        });

        picker.Choose(1);
        picker.Choose(0);

        calls.Should().Be(0);
        picker.Selected.Should().Equal(0);
        picker.State.Should().Be(CardState.Waiting);
    }

    [Fact]
    public async Task Pressing_send_twice_sends_once()
    {
        var calls = 0;
        var completion = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var picker = CardFixtures.Picker(answer =>
        {
            calls++;
            answer.Choices.Should().Equal(1);
            return completion.Task;
        });
        picker.Choose(1);

        var sent = picker.Send();
        await picker.Send();
        calls.Should().Be(1);
        picker.Note.Should().Be("Sending your answer.");
        completion.SetResult(null);
        await sent;
        picker.Note.Should().Be("You chose Returns.");
    }

    [Fact]
    public async Task Something_else_sends_the_typed_text()
    {
        CardAnswer? sent = null;
        var picker = CardFixtures.Picker(answer =>
        {
            sent = answer;
            return Task.FromResult<string?>(null);
        });
        picker.Choose(0);
        picker.OpenSomethingElse();
        picker.OtherOpen.Should().BeTrue();
        picker.Selected.Should().BeEmpty("a single choice gives way to the typed answer");
        picker.CanSend.Should().BeFalse("nothing is typed yet");

        picker.OtherText = "Stock as well";
        await picker.Send();

        sent.Should().NotBeNull();
        sent!.Text.Should().Be("Stock as well");
        sent.Choices.Should().BeEmpty();
        picker.Note.Should().Be("You answered: Stock as well");
    }

    [Fact]
    public void Back_closes_the_typed_answer_and_keeps_the_text()
    {
        var picker = CardFixtures.Picker(_ => Task.FromResult<string?>(null));
        picker.OpenSomethingElse();
        picker.OtherText = "Stock as well";

        picker.Back();

        picker.OtherOpen.Should().BeFalse();
        picker.OtherText.Should().Be("Stock as well");
    }

    [Fact]
    public async Task A_failed_send_keeps_what_was_typed_and_says_why()
    {
        var picker = CardFixtures.Picker(answer =>
        {
            answer.Text.Should().Be("Stock as well");
            return Task.FromResult<string?>("Try again later.");
        });
        picker.OpenSomethingElse();
        picker.OtherText = "Stock as well";
        await picker.Send();

        picker.State.Should().Be(CardState.Failed);
        picker.OtherText.Should().Be("Stock as well");
        picker.Note.Should().Be("DroverHand could not send your answer. Try again later.");
        picker.CanSend.Should().BeTrue("Try again sends the same words");
    }

    [Fact]
    public async Task Quick_replies_show_only_on_the_newest_reply_until_someone_writes()
    {
        var stored = CardFixtures.Stored();
        var replies = CardFixtures.Waiting<RepliesSpec>().Id;
        var later = Guid.Parse("0196f1a0-0000-7000-8000-0000000000f1");

        bool Shown(IEnumerable<MessageResponse> messages) =>
            CardFixtures.Draw(messages).AllTools().Any(tool => tool.Card is RepliesSpec);

        // The newest reply, nobody has written since.
        Shown(stored.Take(2)).Should().BeTrue();
        // A newer reply of another run takes the row from this one.
        Shown([.. stored.Take(2), CardFixtures.BotSays("A newer reply", later)]).Should().BeFalse();
        // A person's message of any kind removes it.
        Shown([.. stored.Take(2), CardFixtures.PersonSays("Something else")]).Should().BeFalse();
        // So does a press, stored as an answer to the card.
        Shown([.. stored.Take(2), CardFixtures.PersonSays("Pause", new CardAnswer(replies, [1]))]).Should().BeFalse();

        // In the view model, a press sends the reply's index and the row is gone after it.
        CardAnswer? sent = null;
        var model = new CardViewModel(CardFixtures.Waiting<RepliesSpec>(), answer =>
        {
            sent = answer;
            return Task.FromResult<string?>(null);
        });
        model.CanAnswer.Should().BeTrue();
        await model.Reply(1);
        sent!.Choices.Should().Equal(1);
        model.CanAnswer.Should().BeFalse();
        await model.Reply(0);
        sent.Choices.Should().Equal([1], "a second press sends nothing");
    }

    [Fact]
    public async Task A_card_larger_than_the_default_bounds_is_held_whole()
    {
        var options = Enumerable.Range(1, 100).Select(number => $"Option {number}").ToArray();
        var fields = Enumerable.Range(1, 60).Select(number => new CardField($"f{number}", $"Field {number}", "text", false, null, null, null)).ToArray();
        var rows = Enumerable.Range(1, 1000).Select(number => (IReadOnlyList<string>)[number.ToString(CultureInfo.InvariantCulture), "x"]).ToArray();
        var items = Enumerable.Range(1, 200).Select(number => new CardItem($"Item {number}", "open")).ToArray();
        var figures = Enumerable.Range(1, 50).Select(number => new CardFigure($"{number}", $"Figure {number}", null)).ToArray();
        var cards = CardFixtures.Draw(CardFixtures.Sent(
            new RepliesSpec(options) { Title = "Replies", Fallback = "Replies" },
            new ChoicesSpec(options, Multiple: true) { Title = "Choices", Fallback = "Choices" },
            new FormSpec(fields) { Title = "Form", Fallback = "Form" },
            new ChecklistSpec(items) { Title = "Checklist", Fallback = "Checklist" },
            new TableSpec(["Number", "Other"], rows) { Title = "Table", Fallback = "Table" },
            new BoardSpec(figures, items, null) { Title = "Board", Fallback = "Board" }))
            .AllTools().Where(tool => tool.Card is not null).ToList();

        cards.Should().HaveCount(6);
        ((RepliesSpec)cards[0].Card!).Replies.Should().Equal(options);
        ((ChoicesSpec)cards[1].Card!).Choices.Should().Equal(options);
        ((FormSpec)cards[2].Card!).Fields.Should().HaveCount(60);
        ((ChecklistSpec)cards[3].Card!).Items.Should().HaveCount(200);
        ((TableSpec)cards[4].Card!).Rows.Should().HaveCount(1000);
        ((BoardSpec)cards[5].Card!).Figures.Should().HaveCount(50);

        CardAnswer? sent = null;
        var picker = new CardViewModel(cards[1], answer =>
        {
            sent = answer;
            return Task.FromResult<string?>(null);
        });
        picker.Choose(0);
        picker.Choose(99);
        await picker.Send();
        sent!.Choices.Should().Equal(0, 99);
        var reply = new CardViewModel(cards[0], answer =>
        {
            sent = answer;
            return Task.FromResult<string?>(null);
        });
        await reply.Reply(99);
        sent.Choices.Should().Equal(99);
    }

    [Fact]
    public async Task A_form_marks_missing_values_and_checks_number_bounds_and_dates()
    {
        var form = CardFixtures.Form(
            [
                new("name", "Name", "text", true, null, null, null),
                new("people", "People", "number", true, 2, 8, null),
                new("date", "Date", "date", true, null, null, null),
            ],
            _ => throw new InvalidOperationException("The invalid form must not send."));

        form.SetValue("people", "9");
        form.FieldProblems["people"].Should().Be("People is between 2 and 8.");
        form.SetValue("date", "2026-02-31");
        form.FieldProblems["date"].Should().Be("Date is a date such as 2026-12-31.");
        await form.Send();
        form.FieldProblems["name"].Should().Be("Name is needed.");
        form.SetValue("people", "8");
        form.FieldProblems.Should().NotContainKey("people");
    }

    [Fact]
    public async Task A_form_sends_twenty_fields_and_a_typed_alternative()
    {
        CardAnswer? sent = null;
        IReadOnlyList<CardField> fields =
        [
            .. Enumerable.Range(1, 19).Select(index => new CardField($"field{index}", $"Field {index}", "text", true, null, null, null)),
            new("room", "Room", "choice", true, null, null, ["Small room", "Large room"]),
        ];
        var form = CardFixtures.Form(fields, answer =>
        {
            sent = answer;
            return Task.FromResult<string?>(null);
        });

        foreach (var field in fields.Take(19))
        {
            form.SetValue(field.Name, field.Label);
        }

        form.SetValue("room", "Outside", somethingElse: true);
        await form.Send();
        sent!.Values.Should().HaveCount(20);
        sent.Values!["room"].Should().Be("Outside");
        sent.OtherFields.Should().Equal("room");
        form.Answer.Should().Be(sent);
        form.AnsweredWords.Should().Be("You sent this form.");
    }

    [Fact]
    public async Task A_refused_answer_shows_the_answer_that_the_server_already_has()
    {
        var stored = CardFixtures.Draw(CardFixtures.Stored()).AllTools().Single(tool => tool.Card is ChoicesSpec);
        var result = new TaskCompletionSource<string?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var model = CardFixtures.Picker(_ => result.Task);
        model.Choose(0);
        var sending = model.Send();
        model.Show(stored);
        result.SetResult("This card has already been answered, or the conversation has moved on.");
        await sending;

        model.State.Should().Be(CardState.AnsweredElsewhere);
        model.Note.Should().Be("Answered on another device.");
        model.AnsweredWords.Should().Be("You chose Returns.");
    }

    #endregion
}
