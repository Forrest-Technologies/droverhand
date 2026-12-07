namespace Drover.Server.Tests;

/// <summary>
/// Rules written as a sentence through the rules API over real PostgreSQL: what is accepted and refused at save, what
/// the read-back says, and that "Try it" runs the same two steps a run does and answers with the outcome and the
/// probability. The decision model is scripted. Every value here is a sample.
/// </summary>
public sealed class JudgedRulesApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string AskFirst = "Always ask me before sending an email.";

    private readonly ScriptedDecisionModel judge = new();

    private bool connected = true;

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(new ScriptedModel()));
        services.AddSingleton<FindDecisionModel>(_ => (_, _, _) => Task.FromResult<SpaceDecisionModel?>(connected ? new(judge, "scripted-judge", null) : null));
    }

    #endregion

    #region Saving

    [Fact]
    public async Task A_sentence_rule_is_saved_and_read_back_with_its_numbers_and_what_it_is_not()
    {
        var (client, bot) = await SignedInWithBot();

        var saved = await Send<BotRuleResponse>(client.Post($"{bot}/rules", AskBeforeMail(0.9)), HttpStatusCode.Created);

        var condition = saved.Conditions.Should().ContainSingle(read => read.Kind == "judged").Subject;
        condition.Statement.Should().Be(AskFirst);
        condition.MinConfidence.Should().Be(0.9);
        saved.Notes.Should().ContainSingle().Which.Should().Contain("Require approval for irreversible actions");
    }

    [Fact]
    public async Task With_no_decision_model_the_read_back_says_the_rule_cannot_be_checked()
    {
        connected = false;
        var (client, bot) = await SignedInWithBot();
        await Send<BotRuleResponse>(client.Post($"{bot}/rules", AskBeforeMail()), HttpStatusCode.Created);

        var listed = await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK);

        listed.Single().Notes.Should().ContainSingle().Which.Should().Contain("No decision model is connected").And.Contain("Calls in scope need approval");
    }

    [Theory]
    [MemberData(nameof(RefusedRules))]
    public async Task A_sentence_rule_that_cannot_hold_is_refused_at_save_with_the_reason(string what, BotRuleBody body, string expected)
    {
        var (client, bot) = await SignedInWithBot();

        var refused = await client.Post($"{bot}/rules", body);

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
        (await Title(refused)).Should().Contain(expected, what);
    }

    public static TheoryData<string, BotRuleBody, string> RefusedRules() => new()
    {
        { "after a tool", new("Sample", true, "after_tool", "block", [Sentence()]), "before a tool is used or before the bot replies" },
        { "when a message arrives", new("Sample", true, "message_arrives", "stop", [Sentence()]), "before a tool is used or before the bot replies" },
        { "redacting", new("Sample", true, "before_reply", "redact", [Sentence()]), "cannot redact" },
        { "two sentences", new("Sample", true, "before_tool", "ask", [Sentence(), Sentence("Never pay twice.")]), "one sentence" },
        { "no sentence", new("Sample", true, "before_tool", "ask", [new("judged")]), "one sentence" },
        { "too sure", new("Sample", true, "before_tool", "ask", [Sentence() with { MinConfidence = 1.5 }]), "0.50 to 0.99" },
    };

    #endregion

    #region Try It

    [Theory]
    [InlineData(0.92, "applies", "ask")]
    [InlineData(0.05, "passes", null)]
    [InlineData(0.61, "unsure", "ask")]
    public async Task Try_it_runs_the_real_check_and_answers_with_the_outcome_and_the_probability(double applies, string judgment, string? effect)
    {
        judge.Applies = applies;
        var (client, bot) = await SignedInWithBot();
        await Send<BotRuleResponse>(client.Post($"{bot}/rules", AskFirstRule()), HttpStatusCode.Created);

        var tried = await Send<TryRulesResponse>(client.Post($"{bot}/rules/try", new TryRulesRequest("before_tool", "email.send", """{"to":"sam@example.org"}""", null)), HttpStatusCode.OK);

        tried.Judgment.Should().Be(judgment);
        tried.Probability.Should().Be(applies);
        tried.Effect.Should().Be(effect);
        judge.Requests.Should().ContainSingle().Which.State["action"].Should().Contain("sam@example.org");
        judge.ScopeOpen.Should().ContainSingle().Which.Should().BeFalse("the model is asked with no tenant scope open");
    }

    [Fact]
    public async Task Try_it_checks_a_draft_sentence_rule()
    {
        judge.Applies = 0.97;
        var (client, bot) = await SignedInWithBot();

        var tried = await Send<TryRulesResponse>(
            client.Post($"{bot}/rules/try", new TryRulesRequest("before_reply", null, null, "It ships tomorrow, promise.", new BotRuleBody("No promises", true, "before_reply", "block", [Sentence("Never promise a delivery date.")]))),
            HttpStatusCode.OK);

        tried.Judgment.Should().Be("applies");
        tried.Effect.Should().Be("block");
        tried.RuleName.Should().Be("No promises");
    }

    [Fact]
    public async Task With_no_decision_model_try_it_says_a_person_would_be_asked()
    {
        connected = false;
        var (client, bot) = await SignedInWithBot();
        await Send<BotRuleResponse>(client.Post($"{bot}/rules", AskFirstRule()), HttpStatusCode.Created);

        var tried = await Send<TryRulesResponse>(client.Post($"{bot}/rules/try", new TryRulesRequest("before_tool", "email.send", "{}", null)), HttpStatusCode.OK);

        tried.Judgment.Should().Be("unsure");
        tried.Probability.Should().BeNull();
        tried.Effect.Should().Be("ask");
        tried.Why.Should().Contain("no decision model is connected");
        judge.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_read_can_be_tried_against_a_scoped_edit_with_no_decision_model()
    {
        connected = false;
        var (client, bot) = await SignedInWithBot();
        var saved = await Send<BotRuleResponse>(client.Post($"{bot}/rules", AskFirstRule()), HttpStatusCode.Created);
        var sample = new TryRulesRequest("before_tool", "time.now", "{}", null);

        var before = await Send<TryRulesResponse>(client.Post($"{bot}/rules/try", sample), HttpStatusCode.OK);
        var draft = sample with { Draft = AskBeforeMail(), DraftRuleId = saved.Id };
        var after = await Send<TryRulesResponse>(client.Post($"{bot}/rules/try", draft), HttpStatusCode.OK);

        before.Effect.Should().Be("ask");
        after.Effect.Should().BeNull();
        judge.Requests.Should().BeEmpty();
        var listed = await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK);
        listed.Should().ContainSingle().Which.Conditions.Should().BeEquivalentTo(saved.Conditions);
    }

    [Fact]
    public async Task Try_it_on_a_missing_bot_is_not_found()
    {
        var (client, bot) = await SignedInWithBot();
        var missing = $"{bot[..bot.LastIndexOf('/')]}/{Guid.CreateVersion7()}";

        var tried = await client.Post($"{missing}/rules/try", new TryRulesRequest("before_reply", null, null, "Sample"));

        tried.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Reading A Sentence

    [Fact]
    public async Task Reading_a_sentence_returns_a_draft_and_stores_nothing()
    {
        judge.Answer = (_, _) => Task.FromResult(Choices(("when", "before_reply"), ("then", "stop"), ("applies", "every")));
        var (client, bot) = await SignedInWithBot();

        var read = await Send<SentenceReading>(client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest(AskFirst)), HttpStatusCode.OK);
        var listed = await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK);

        read.Note.Should().BeNull();
        read.Draft.Checkpoint.Should().Be("before_reply");
        read.Draft.Effect.Should().Be("stop");
        read.Draft.Enabled.Should().BeTrue();
        read.Draft.Conditions.Should().ContainSingle().Which.Should().Match<RuleConditionBody>(condition => condition.Kind == "judged" && condition.Statement == AskFirst);
        listed.Should().BeEmpty();
        judge.Requests.Should().ContainSingle();
        judge.Requests[0].State["sentence"].Should().Be(AskFirst);
        judge.Requests[0].Questions.Select(question => question.Name).Should().Equal("when", "then", "applies");
        judge.ScopeOpen.Should().ContainSingle().Which.Should().BeFalse("the model is asked with no tenant scope open");
    }

    [Fact]
    public async Task A_reply_that_would_ask_is_read_as_holding_the_bot_to_the_sentence()
    {
        judge.Answer = (_, _) => Task.FromResult(Choices(("when", "before_reply"), ("then", "ask"), ("applies", "changing")));
        var (client, bot) = await SignedInWithBot();

        var read = await Send<SentenceReading>(client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest(AskFirst)), HttpStatusCode.OK);

        read.Draft.Checkpoint.Should().Be("before_reply");
        read.Draft.Effect.Should().Be("block");
        read.Draft.Conditions.Should().NotContain(condition => condition.Kind == "tool_kind");
    }

    [Fact]
    public async Task A_failed_reading_returns_the_default_draft()
    {
        judge.Answer = (_, _) => Task.FromResult(new DecisionAnswer(new Dictionary<string, DecisionResult>(), 0));
        var (client, bot) = await SignedInWithBot();

        var read = await Send<SentenceReading>(client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest(AskFirst)), HttpStatusCode.OK);
        var listed = await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK);

        read.Note.Should().Be(SentenceRuleOffer.CouldNotRead);
        read.Draft.Checkpoint.Should().Be("before_tool");
        read.Draft.Effect.Should().Be("ask");
        read.Draft.Name.Should().Be(AskFirst);
        read.Draft.Conditions.Should().Contain(condition =>
            condition.Kind == "tool_kind" && condition.ToolKinds!.Contains("write") && condition.ToolKinds!.Contains("critical"));
        read.Draft.Conditions.Should().ContainSingle(condition => condition.Kind == "judged").Which.Statement.Should().Be(AskFirst);
        listed.Should().BeEmpty();
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("one\ntwo")]
    [InlineData("one\rtwo")]
    [InlineData("one\ttwo")]
    public async Task A_sentence_that_is_not_one_line_is_refused(string sentence)
    {
        var (client, bot) = await SignedInWithBot();

        var refused = await client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest(sentence));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Be("Write the rule as one line of up to 200 characters.");
        judge.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_sentence_of_200_characters_is_read_and_its_name_is_capped()
    {
        var sentence = new string('a', 200);
        var (client, bot) = await SignedInWithBot();

        var read = await Send<SentenceReading>(client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest($"  {sentence}  ")), HttpStatusCode.OK);
        var tooLong = await client.Post($"{bot}/rules/read-sentence", new ReadSentenceRequest($"{sentence}b"));

        read.Draft.Name.Should().HaveLength(100);
        read.Draft.Conditions.Should().ContainSingle(condition => condition.Kind == "judged").Which.Statement.Should().HaveLength(200);
        tooLong.StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    [Fact]
    public async Task The_options_say_whether_a_sentence_can_be_read()
    {
        var (client, bot) = await SignedInWithBot();
        var missing = $"{bot[..bot.LastIndexOf('/')]}/{Guid.CreateVersion7()}";

        var offered = await Send<BotRuleOptions>(client.Get($"{bot}/rules/options"), HttpStatusCode.OK);
        connected = false;
        var none = await Send<BotRuleOptions>(client.Get($"{bot}/rules/options"), HttpStatusCode.OK);
        var still = await client.Get($"{missing}/rules/options");

        offered.SentenceRules.Should().Be(SentenceRuleOffer.Available);
        none.SentenceRules.Should().Be(SentenceRuleOffer.NoDecisionModel);
        still.StatusCode.Should().Be(HttpStatusCode.OK, "the answer is the server's, the same for every bot");
    }

    [Fact]
    public async Task A_member_cannot_read_a_sentence()
    {
        var (_, bot) = await SignedInWithBot();
        var spaceId = Guid.Parse(bot.Split('/')[3]);
        var member = await SeedMember(spaceId, "member", MembershipRole.Member);
        var outsider = await SeedPerson("outsider");
        var asMember = await SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider.Email, outsider.Password);
        var elsewhere = bot.Replace(spaceId.ToString(), outsider.SpaceId.ToString(), StringComparison.Ordinal);
        var request = new ReadSentenceRequest(AskFirst);

        (await asMember.Post($"{bot}/rules/read-sentence", request)).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asOutsider.Post($"{bot}/rules/read-sentence", request)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Post($"{elsewhere}/rules/read-sentence", request)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        judge.Requests.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private static DecisionAnswer Choices(params (string Name, string Choice)[] picked)
    {
        var answers = new Dictionary<string, DecisionResult>(StringComparer.Ordinal);

        foreach (var (name, choice) in picked)
        {
            answers[name] = new DecisionResult { Choices = new Dictionary<string, double>(StringComparer.Ordinal) { [choice] = 0.9 } };
        }

        return new DecisionAnswer(answers, 10);
    }

    private static BotRuleBody AskFirstRule() => new("Ask before mail", true, "before_tool", "ask", [Sentence()]);

    private static BotRuleBody AskBeforeMail(double? confidence = null) =>
        new("Ask before mail", true, "before_tool", "ask", [new("tool_kind") { ToolKinds = ["write"] }, Sentence() with { MinConfidence = confidence }]);

    private static RuleConditionBody Sentence(string statement = AskFirst) => new("judged") { Statement = statement };

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> Send<T>(Task<HttpResponseMessage> request, HttpStatusCode expected)
    {
        var response = await request;
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    /// <summary>A signed-in owner of a new space with one bot on a new connection, and the bot's address under the API.</summary>
    private async Task<(ApiClient Client, string Bot)> SignedInWithBot()
    {
        var person = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        var space = $"/api/spaces/{person.SpaceId}";
        var connection = await Send<ModelConnectionSummary>(
            client.Post($"{space}/model-connections", new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "For Helper", null, null, "scripted")),
            HttpStatusCode.Created);
        var bot = await Send<BotSummary>(client.Post($"{space}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)), HttpStatusCode.Created);
        return (client, $"{space}/bots/{bot.Id}");
    }

    #endregion
}
