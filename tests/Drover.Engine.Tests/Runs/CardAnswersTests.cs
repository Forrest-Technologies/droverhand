namespace Drover.Engine.Tests.Runs;

public sealed class CardAnswersTests(PostgresServer postgres)
{
    #region Private Fields

    private static readonly JsonSerializerOptions cardJson = new() { AllowOutOfOrderMetadataProperties = true };

    private const string Picker =
        """{"kind":"choices","title":"Which report?","choices":["Sales","Returns","Stock"],"multiple":false}""";

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_choice_is_written_from_the_stored_card_and_can_only_be_answered_once()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var answer = new CardAnswer(cardId, Choices: [1]);

        var answered = await Task.WhenAll(Post(world, threadId, answer), Post(world, threadId, answer));

        answered.Select(result => result.Problem).Should().BeEquivalentTo([PostProblem.None, PostProblem.Closed]);
        var stored = (await world.ReadMessages(threadId)).Single(message => message.Parts.OfType<AnswerPart>().Any());
        stored.Parts.OfType<TextPart>().Should().ContainSingle().Which.Text.Should().Be("Returns");
        var storedAnswer = stored.Parts.OfType<AnswerPart>().Should().ContainSingle().Which;
        storedAnswer.ToolCallId.Should().Be(cardId);
        storedAnswer.Choices.Should().Equal(1);
        stored.ToResponse().Parts.Should().Contain(part => part.Kind == "answer" && part.Answer!.ToolCallId == cardId);
    }

    [Fact]
    public async Task Answering_one_of_three_cards_from_a_run_leaves_the_other_two_answerable()
    {
        var (world, threadId, cards) = await ShowThree();
        await using var owned = world;

        (await Post(world, threadId, new CardAnswer(cards[1], Choices: [1]))).Problem.Should().Be(PostProblem.None);
        (await Post(world, threadId, new CardAnswer(cards[0], Choices: [0]))).Problem.Should().Be(PostProblem.None);
        (await Post(world, threadId, new CardAnswer(cards[2], Choices: [2]))).Problem.Should().Be(PostProblem.None);

        var answered = (await world.ReadMessages(threadId)).SelectMany(message => message.Parts).OfType<AnswerPart>()
            .Select(part => part.ToolCallId);
        answered.Should().BeEquivalentTo(cards);
    }

    [Fact]
    public async Task A_typed_message_after_the_cards_closes_every_unanswered_card()
    {
        var (world, threadId, cards) = await ShowThree();
        await using var owned = world;

        await world.Post(threadId, "I want to do something else.");
        var answers = await Task.WhenAll(cards.Select((card, index) =>
            Post(world, threadId, new CardAnswer(card, Choices: [index]))));

        answers.Should().OnlyContain(answer => answer.Problem == PostProblem.Closed);
    }

    [Fact]
    public async Task A_card_cannot_be_answered_twice()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;

        var first = await Post(world, threadId, new CardAnswer(cardId, Choices: [0]));
        var second = await Post(world, threadId, new CardAnswer(cardId, Choices: [1]));

        first.Problem.Should().Be(PostProblem.None);
        second.Problem.Should().Be(PostProblem.Closed);
    }

    [Fact]
    public async Task Something_else_uses_the_typed_words()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var empty = await Post(world, threadId, new CardAnswer(cardId));
        empty.Problem.Should().Be(PostProblem.Invalid);

        var typed = await Post(world, threadId, new CardAnswer(cardId, Text: "All three\nfor this month"));
        typed.Problem.Should().Be(PostProblem.None);
        typed.Message!.Parts.OfType<TextPart>().Single().Text.Should().Be("All three\nfor this month");
    }

    [Fact]
    public async Task The_words_of_an_answer_are_unchanged_by_the_quote()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var answer = new CardAnswer(cardId, Choices: [1]);
        var result = (await world.ReadMessages(threadId)).SelectMany(message => message.Parts)
            .OfType<ToolResultPart>().Single(part => part.ToolCallId == cardId).Result;
        var card = result.Deserialize<CardSpec>(cardJson)!;

        (await Post(world, threadId, answer)).Problem.Should().Be(PostProblem.None);
        var stored = (await world.ReadMessages(threadId)).Single(message => message.Parts.OfType<AnswerPart>().Any());

        stored.Parts.OfType<TextPart>().Single().Text.Should().Be(CardText.Words(card, answer));
        stored.Parts.OfType<TextPart>().Single().Text.Should().Be("Returns");
    }

    [Theory]
    [InlineData(8, false)]
    [InlineData(-1, false)]
    [InlineData(1, true)]
    public async Task A_wrong_index_or_an_extra_payload_is_refused(int index, bool extra)
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var answer = new CardAnswer(cardId, Choices: [index]);
        var refused = await Post(world, threadId, answer, text: extra ? "Unrelated words" : string.Empty);
        refused.Problem.Should().Be(PostProblem.Invalid);
    }

    [Fact]
    public async Task A_new_person_message_closes_the_card_and_a_call_from_another_thread_is_invalid()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var elsewhere = await world.NewThread();
        (await Post(world, elsewhere, new CardAnswer(cardId, Choices: [0]))).Problem.Should().Be(PostProblem.Invalid);

        await world.Post(threadId, "I want to work on something else.");
        var closed = await Post(world, threadId, new CardAnswer(cardId, Choices: [0]));
        closed.Problem.Should().Be(PostProblem.Closed);
        closed.Detail.Should().Be("This card has already been answered, or the conversation has moved on.");
    }

    [Fact]
    public async Task A_shared_thread_member_cannot_answer_a_card_that_a_run_sent_to_someone_else()
    {
        var (world, threadId, cardId) = await Show(Picker, shared: true);
        await using var owned = world;
        var other = await world.AddMember(MembershipRole.Member);
        var refused = await Post(world, threadId, new CardAnswer(cardId, Choices: [0]), userId: other);

        refused.Problem.Should().Be(PostProblem.NotPrincipal);
        (await world.ReadMessages(threadId)).SelectMany(message => message.Parts).OfType<AnswerPart>().Should().BeEmpty();
    }

    [Fact]
    public async Task A_form_choice_distinguishes_a_shown_option_from_other_text()
    {
        const string Form = """
            {"kind":"form","title":"Report format","fields":[
                {"name":"format","label":"Format","type":"choice","required":true,"options":["Table","Summary"]}
            ]}
            """;
        var (world, threadId, cardId) = await Show(Form);
        await using var owned = world;

        var answer = new CardAnswer(cardId, Values: new Dictionary<string, string> { ["format"] = "Bullet points" });
        (await Post(world, threadId, answer)).Problem.Should().Be(PostProblem.Invalid);
        var chosen = await Post(world, threadId, answer with { OtherFields = ["format"] });

        chosen.Problem.Should().Be(PostProblem.None);
        chosen.Message!.Parts.OfType<TextPart>().Single().Text.Should().Be("Format: Bullet points");
    }

    [Fact]
    public async Task The_card_fallback_and_its_answer_are_in_both_exports()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        (await Post(world, threadId, new CardAnswer(cardId, Choices: [1]))).Problem.Should().Be(PostProblem.None);

        var export = await world.Transact(services =>
            services.GetRequiredService<ConversationExporter>().Export(threadId, RunWorld.Token));
        var markdown = Encoding.UTF8.GetString(export!.ToMarkdown());
        var json = Encoding.UTF8.GetString(export!.ToJson());
        markdown.Should().Contain("Which report?").And.Contain("4. Something else").And.Contain("Returns");
        json.Should().Contain("cardFallback").And.Contain("4. Something else").And.Contain("\"text\": \"Returns\"");
    }

    [Fact]
    public async Task The_normal_message_limit_applies_to_something_else()
    {
        var (world, threadId, cardId) = await Show(Picker);
        await using var owned = world;
        var refused = await Post(world, threadId, new CardAnswer(cardId, Text: new string('x', RunService.MaxMessageLength + 1)));
        refused.Problem.Should().Be(PostProblem.Invalid);
        refused.Detail.Should().Be($"Write a message of up to {RunService.MaxMessageLength} characters.");

        var answer = new string('a', 2500);
        var posted = await Post(world, threadId, new CardAnswer(cardId, Text: answer));
        posted.Message!.Parts.OfType<TextPart>().Single().Text.Should().Be(answer);
    }

    #endregion

    #region Private Methods

    private async Task<(RunWorld World, Guid ThreadId, IReadOnlyList<Guid> CardIds)> ShowThree()
    {
        var world = await RunWorld.Create(postgres, new ScriptedModel(
            [
                new ToolCallOutput("card0", "conversation_show", Picker),
                new ToolCallOutput("card1", "conversation_show", Picker),
                new ToolCallOutput("card2", "conversation_show", Picker),
            ],
            [new TextOutput("Choose the next step.")],
            [new TextOutput("Got it.")],
            [new TextOutput("Got it.")],
            [new TextOutput("Got it.")]));
        world.StartHost();
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "Show three cards.");
        await world.WaitForStatus(runId, RunStatus.Completed);

        var calls = await world.ReadToolCalls(runId);
        calls.Should().HaveCount(3);
        calls.Should().OnlyContain(call => call.Status == ToolCallStatus.Completed && !call.IsError);
        var cards = new[] { ToolCallIds.For(runId, "card0"), ToolCallIds.For(runId, "card1"), ToolCallIds.For(runId, "card2") };
        calls.Select(call => call.Id).Should().BeEquivalentTo(cards);
        return (world, threadId, cards);
    }

    private async Task<(RunWorld World, Guid ThreadId, Guid CardId)> Show(string card, bool shared = false)
    {
        var world = await RunWorld.Create(postgres, new ScriptedModel(
            [new ToolCallOutput("card", "conversation_show", card)],
            [new TextOutput("Choose the next step.")],
            [new TextOutput("Got it.")]));
        world.StartHost();
        var threadId = shared ? await world.NewSharedThread() : await world.NewThread();
        var run = await world.Post(threadId, "Show a card.");
        await world.WaitForStatus(run, RunStatus.Completed);
        var call = (await world.ReadToolCalls(run)).Single();
        call.Status.Should().Be(ToolCallStatus.Completed);
        call.IsError.Should().BeFalse();
        return (world, threadId, call.Id);
    }

    private static Task<MessagePost> Post(RunWorld world, Guid threadId, CardAnswer answer, string text = "", Guid? userId = null) =>
        world.WithServiceAs<RunService, MessagePost>(userId ?? world.UserId,
            service => service.PostMessage(threadId, text, [], false, userId ?? world.UserId, RunWorld.Token, answer));

    #endregion
}
