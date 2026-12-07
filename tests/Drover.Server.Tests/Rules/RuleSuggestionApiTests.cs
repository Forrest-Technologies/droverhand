namespace Drover.Server.Tests.Rules;

/// <summary>
/// The shared shape of the rule suggestions API tests: the helpers to set a space up, post a message, seed a
/// suggestion, and read it back. Suggestions are seeded as rows; creating one is covered by the engine tests.
/// </summary>
public abstract class RuleSuggestionApiTestBase(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Properties

    protected static TimeSpan Patience { get; } = TimeSpan.FromSeconds(30);

    protected ScriptedModel Script { get; } = new([new TextOutput("Noted.")]);

    protected ScriptedModelProvider? Model { get; set; }

    protected const string AskFirst = "Always ask me before sending an email.";

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => Model ??= new ScriptedModelProvider(Script));

    #endregion

    #region Test Setup

    protected static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    protected async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    protected static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    protected static async Task<ThreadSummary> OpenMain(ApiClient client, Guid spaceId, Guid botId)
    {
        var response = await client.Put($"{Space(spaceId)}/bots/{botId}/main-thread");
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<ThreadSummary>(Token))!;
    }

    protected static async Task WaitForRun(ApiClient client, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (run.Status is "completed" or "failed")
            {
                run.Status.Should().Be("completed", run.Error?.Message);
                return;
            }

            (watch.Elapsed < Patience).Should().BeTrue($"run {runId} should end; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    protected static async Task<SendMessageResponse> SendAndWait(ApiClient client, Guid spaceId, Guid threadId, string text)
    {
        var sent = await PostFor<SendMessageResponse>(client, $"{Space(spaceId)}/threads/{threadId}/messages", new SendMessageRequest(text), HttpStatusCode.Accepted);
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{sent.Run.Id}");

            if (run.Status is "completed" or "failed")
            {
                run.Status.Should().Be("completed", run.Error?.Message);
                return sent;
            }

            (watch.Elapsed < Patience).Should().BeTrue($"run {sent.Run.Id} should end; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    protected async Task InSpace(Guid spaceId, Guid userId, Func<IServiceProvider, Task> work) =>
        await InSpace<object?>(spaceId, userId, async services =>
        {
            await work(services);
            return null;
        });

    protected async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider);
        await tenant.Commit(Token);
        return result;
    }

    protected Task ShareWithTheSpace(Guid spaceId, Guid ownerId, Guid threadId) =>
        InSpace(spaceId, ownerId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            await db.Threads.Where(thread => thread.Id == threadId)
                .ExecuteUpdateAsync(set => set.SetProperty(thread => thread.AudienceUserId, Audience.Everyone), Token);
        });

    protected Task SeedSuggestion(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid threadId,
        Guid messageId,
        Guid botId,
        bool everyone = false,
        RuleSuggestionStatus status = RuleSuggestionStatus.Waiting,
        string? closedReason = null) =>
        InSpace(person.SpaceId, person.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.RuleSuggestions.Add(new RuleSuggestion
            {
                SpaceId = person.SpaceId,
                AudienceUserId = everyone ? Audience.Everyone : person.UserId,
                ThreadId = threadId,
                MessageId = messageId,
                BotId = botId,
                UserId = person.UserId,
                Statement = AskFirst,
                StatementKey = StatementKey(AskFirst),
                Checkpoint = RuleCheckpoint.BeforeTool,
                Effect = RuleEffect.Ask,
                ToolScope = RuleSuggestionScope.Changes,
                Status = status,
                ClosedReason = closedReason,
                DecidedAt = status is RuleSuggestionStatus.Waiting ? null : DateTimeOffset.UtcNow,
                CreatedAt = DateTimeOffset.UtcNow,
            });
            await db.SaveChangesAsync(Token);
        });

    protected Task<RuleSuggestion> ReadSuggestion((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid messageId) =>
        InSpace(person.SpaceId, person.UserId, services =>
            services.GetRequiredService<DroverDbContext>().RuleSuggestions.SingleAsync(suggestion => suggestion.MessageId == messageId, Token));

    protected Task SetRole((string Email, string Password, Guid UserId, Guid SpaceId) person, MembershipRole role) =>
        InSpace(person.SpaceId, person.UserId, services =>
            services.GetRequiredService<DroverDbContext>().Memberships
                .Where(member => member.SpaceId == person.SpaceId && member.UserId == person.UserId)
                .ExecuteUpdateAsync(set => set.SetProperty(member => member.Role, role), Token));

    protected static string StatementKey(string statement) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(statement.Trim().ToLowerInvariant()))).ToLowerInvariant();

    protected static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    protected static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}

/// <summary>
/// The rule suggestions API with everything else about the server at its defaults: what a person sees on their
/// message, who may answer a suggestion, and what happens to the suggestion and its bot.
/// </summary>
public sealed class RuleSuggestionApiTests(PostgresServer postgres) : RuleSuggestionApiTestBase(postgres)
{
    #region Tests

    [Fact]
    public async Task The_authors_message_carries_the_suggestion_and_nobody_else_sees_it()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var thread = await OpenMain(asAlice, alice.SpaceId, bot.Id);
        await ShareWithTheSpace(alice.SpaceId, alice.UserId, thread.Id);
        var sent = await PostFor<SendMessageResponse>(asAlice, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages", new SendMessageRequest(AskFirst), HttpStatusCode.Accepted);
        await WaitForRun(asAlice, alice.SpaceId, sent.Run.Id);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id, everyone: true);

        var mine = await GetFor<List<MessageResponse>>(asAlice, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");
        var theirs = await GetFor<List<MessageResponse>>(asMember, $"{Space(alice.SpaceId)}/threads/{thread.Id}/messages");

        var mineCarries = mine.Single(message => message.Id == sent.Message.Id).Suggestion;
        mineCarries.Should().NotBeNull();
        mineCarries!.Sentence.Should().Be(AskFirst);
        mineCarries.WhatItDoes.Should().Be("Before a tool that changes something. Asks you.");
        mineCarries.Status.Should().Be("waiting");
        mineCarries.BotId.Should().Be(bot.Id);
        theirs.Single(message => message.Id == sent.Message.Id).Suggestion.Should().BeNull("the member is not the one it was made for");
    }

    [Fact]
    public async Task Yes_adds_the_rule_writes_the_audit_entry_with_the_suggestion_and_stays_idempotent()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);

        var stored = await ReadSuggestion(alice, sent.Message.Id);
        var answer = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"), HttpStatusCode.OK);

        answer.Status.Should().Be("added");
        answer.RuleId.Should().NotBeNull();
        answer.Sentence.Should().Be(AskFirst);
        answer.WhatItDoes.Should().Be("Before a tool that changes something. Asks you.");

        var again = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"), HttpStatusCode.OK);
        again.RuleId.Should().Be(answer.RuleId);

        var rules = await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/rules");
        rules.Should().ContainSingle(rule => rule.Conditions.Any(condition => condition.Kind == "judged" && condition.Statement == AskFirst));

        var audit = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(bot.Id, Token));
        audit.Should().Contain(entry => entry.Action == "rule.added" && entry.Data.ToString().Contains(stored.Id.ToString()));
    }

    [Fact]
    public async Task Yes_for_all_bots_adds_the_rule_for_every_bot_in_the_space()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var answer = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes", AllBots: true), HttpStatusCode.OK);

        answer.Status.Should().Be("added");
        answer.AllBots.Should().BeTrue("the card says whom the rule went to, after a reload too");
        (await ReadSuggestion(alice, sent.Message.Id)).ForAllBots.Should().BeTrue();
        var forAll = await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/rules");
        forAll.Should().ContainSingle().Which.Should().Match<BotRuleResponse>(rule => rule.Id == answer.RuleId && rule.AllBots);
        var onBot = await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/rules");
        onBot.Should().ContainSingle().Which.Should().Match<BotRuleResponse>(rule => rule.Id == answer.RuleId && rule.Inherited, "the bot follows it as a rule for all bots, not one of its own");
        var audit = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(alice.SpaceId, Token));
        audit.Should().Contain(entry => entry.Action == "space_rule.added" && entry.Data.ToString().Contains(stored.Id.ToString()));
    }

    [Fact]
    public async Task No_declines_and_yes_afterwards_adds_it_after_all()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var declined = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("no"), HttpStatusCode.OK);
        declined.Status.Should().Be("declined");
        var added = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"), HttpStatusCode.OK);

        added.Status.Should().Be("added");
        var rules = await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/rules");
        rules.Should().ContainSingle();
    }

    [Fact]
    public async Task No_after_no_is_a_conflict()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        _ = await PostFor<RuleSuggestionResponse>(client, $"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("no"), HttpStatusCode.OK);
        var conflict = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("no"));

        conflict.StatusCode.Should().Be(HttpStatusCode.Conflict);
    }

    [Fact]
    public async Task A_closed_suggestion_refuses_any_answer()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id, status: RuleSuggestionStatus.Closed, closedReason: "bot_removed");
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var yes = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));
        var no = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("no"));

        yes.StatusCode.Should().Be(HttpStatusCode.Conflict);
        no.StatusCode.Should().Be(HttpStatusCode.Conflict);
    }

    [Fact]
    public async Task Another_member_of_a_shared_conversation_gets_404()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var thread = await OpenMain(asAlice, alice.SpaceId, bot.Id);
        await ShareWithTheSpace(alice.SpaceId, alice.UserId, thread.Id);
        var sent = await SendAndWait(asAlice, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id, everyone: true);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var answered = await asMember.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));

        answered.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await ReadSuggestion(alice, sent.Message.Id)).Status.Should().Be(RuleSuggestionStatus.Waiting);
    }

    [Fact]
    public async Task Another_space_gets_404()
    {
        var alice = await SeedPerson("alice");
        var outsider = await SeedPerson("outsider");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asOutsider = await SignIn(outsider.Email, outsider.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var thread = await OpenMain(asAlice, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(asAlice, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var answered = await asOutsider.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));

        answered.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Yes_when_the_bot_is_gone_closes_the_suggestion_with_the_reason()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);
        await InSpace(alice.SpaceId, alice.UserId, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            return db.Bots.Where(found => found.Id == bot.Id).ExecuteUpdateAsync(set => set.SetProperty(found => found.Status, BotStatus.Removed), Token);
        });

        var answered = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));

        answered.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await ReadSuggestion(alice, sent.Message.Id)).Should().Match<RuleSuggestion>(suggestion =>
            suggestion.Status == RuleSuggestionStatus.Closed && suggestion.ClosedReason == "bot_removed");
    }

    [Fact]
    public async Task Yes_when_the_person_may_no_longer_edit_rules_closes_the_suggestion_with_the_reason()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);
        await SetRole(alice, MembershipRole.Member);

        var answered = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));

        answered.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await ReadSuggestion(alice, sent.Message.Id)).Should().Match<RuleSuggestion>(suggestion =>
            suggestion.Status == RuleSuggestionStatus.Closed && suggestion.ClosedReason == "no_longer_editor");
    }

    [Fact]
    public async Task A_member_answering_yes_for_all_bots_adds_no_rule()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);
        await SetRole(alice, MembershipRole.Member);

        var answered = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes", AllBots: true));

        answered.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await ReadSuggestion(alice, sent.Message.Id)).Should().Match<RuleSuggestion>(suggestion =>
            suggestion.Status == RuleSuggestionStatus.Closed && suggestion.RuleId == null && !suggestion.ForAllBots);
        await SetRole(alice, MembershipRole.Owner);
        (await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/rules")).Should().BeEmpty("a member cannot add a rule for all bots");
        (await GetFor<List<BotRuleResponse>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/rules")).Should().BeEmpty("nor one for the bot");
    }

    [Fact]
    public async Task Answering_with_anything_but_yes_or_no_is_refused()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var answered = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("maybe"));

        answered.StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    #endregion

}

/// <summary>A server whose operator turned off rules written as a sentence: a yes closes the suggestion and says why.</summary>
public sealed class RuleSuggestionJudgedOffApiTests(PostgresServer postgres) : RuleSuggestionApiTestBase(postgres)
{
    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.AllowJudgedRules)}"] = "false",
    };

    #endregion

    #region Tests

    [Fact]
    public async Task Yes_when_judged_rules_are_off_closes_the_suggestion_with_the_reason()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await OpenMain(client, alice.SpaceId, bot.Id);
        var sent = await SendAndWait(client, alice.SpaceId, thread.Id, AskFirst);
        await SeedSuggestion(alice, thread.Id, sent.Message.Id, bot.Id);
        var stored = await ReadSuggestion(alice, sent.Message.Id);

        var answered = await client.Post($"{Space(alice.SpaceId)}/rule-suggestions/{stored.Id}/answer", new AnswerRuleSuggestionRequest("yes"));

        answered.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await ReadSuggestion(alice, sent.Message.Id)).Should().Match<RuleSuggestion>(suggestion =>
            suggestion.Status == RuleSuggestionStatus.Closed && suggestion.ClosedReason == "judged_rules_off");
    }

    #endregion
}
