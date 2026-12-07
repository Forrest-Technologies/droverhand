namespace Drover.Server.Tests.Rules;

/// <summary>
/// Rules for all bots over the API with real PostgreSQL: saving, reading back, and removing them; how a bot's rule
/// list shows them; switching one off for one bot and the lock that refuses it; who may do any of it; and that one
/// space never sees another's. Every value here is a sample.
/// </summary>
public sealed class SpaceRulesApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Saving

    [Fact]
    public async Task A_rule_for_all_bots_is_saved_read_back_changed_and_removed()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var rules = $"{Space(alice.SpaceId)}/rules";

        var saved = await Send<BotRuleResponse>(client.Post(rules, AskBeforeWrites()), HttpStatusCode.Created);
        var locked = await Send<BotRuleResponse>(client.Put($"{rules}/{saved.Id}", AskBeforeWrites() with { Locked = true }), HttpStatusCode.OK);
        var listed = await Send<List<BotRuleResponse>>(client.Get(rules), HttpStatusCode.OK);
        var refused = await client.Post(rules, new BotRuleBody(" ", true, "before_reply", "block", []));
        var removed = await client.Delete($"{rules}/{saved.Id}");
        var again = await client.Delete($"{rules}/{saved.Id}");

        saved.Should().Match<BotRuleResponse>(rule => rule.AllBots && !rule.Locked && rule.BotId == null && rule.Name == "Ask before anything that writes" && rule.Position == 0);
        locked.Locked.Should().BeTrue();
        listed.Should().ContainSingle().Which.Id.Should().Be(saved.Id);
        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a rule for all bots is checked as a bot's own is");
        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        again.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await Send<List<BotRuleResponse>>(client.Get(rules), HttpStatusCode.OK)).Should().BeEmpty();
    }

    [Fact]
    public async Task The_rules_screen_is_told_whether_written_patterns_are_allowed_and_offers_no_sentence_rules()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);

        var options = await Send<BotRuleOptions>(client.Get($"{Space(alice.SpaceId)}/rules/options"), HttpStatusCode.OK);

        options.WrittenPatterns.Should().BeFalse("the self-hosted preset does not run patterns a person writes");
        options.SentenceRules.Should().Be(SentenceRuleOffer.TurnedOff, "a rule for all bots is not written as a sentence yet");
    }

    [Fact]
    public async Task A_bots_rule_list_shows_the_rules_for_all_bots_first_and_cannot_change_them()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await NewBot(client, alice.SpaceId);
        var own = await Send<BotRuleResponse>(client.Post($"{bot}/rules", NoKeys()), HttpStatusCode.Created);
        var forAll = await Send<BotRuleResponse>(client.Post($"{Space(alice.SpaceId)}/rules", AskBeforeWrites()), HttpStatusCode.Created);

        var listed = await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK);
        var changed = await client.Put($"{bot}/rules/{forAll.Id}", AskBeforeWrites() with { Enabled = false });
        var removed = await client.Delete($"{bot}/rules/{forAll.Id}");

        listed.Select(rule => rule.Id).Should().Equal([forAll.Id, own.Id]);
        listed[0].Should().Match<BotRuleResponse>(rule => rule.AllBots && rule.Inherited && rule.BotId == null && !rule.OffHere);
        listed[1].Should().Match<BotRuleResponse>(rule => !rule.AllBots && !rule.Inherited);
        changed.StatusCode.Should().Be(HttpStatusCode.NotFound, "a bot's rules route reaches only the bot's own rules");
        removed.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region One Bot

    [Fact]
    public async Task A_rule_for_all_bots_is_switched_off_for_one_bot_unless_it_is_locked()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice.Email, alice.Password);
        var bot = await NewBot(client, alice.SpaceId);
        var other = await NewBot(client, alice.SpaceId, "Other");
        var botId = Guid.Parse(bot.Split('/')[^1]);
        var rule = await Send<BotRuleResponse>(client.Post($"{Space(alice.SpaceId)}/rules", AskBeforeWrites()), HttpStatusCode.Created);
        var here = $"{bot}/space-rules/{rule.Id}";

        var off = await Send<BotRuleResponse>(client.Put(here, new SpaceRuleForBotRequest(false)), HttpStatusCode.OK);
        var onBot = (await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK)).Single();
        var onOther = (await Send<List<BotRuleResponse>>(client.Get($"{other}/rules"), HttpStatusCode.OK)).Single();
        var inSettings = (await Send<List<BotRuleResponse>>(client.Get($"{Space(alice.SpaceId)}/rules"), HttpStatusCode.OK)).Single();
        await Send<BotRuleResponse>(client.Put($"{Space(alice.SpaceId)}/rules/{rule.Id}", AskBeforeWrites() with { Locked = true }), HttpStatusCode.OK);
        var refused = await client.Put(here, new SpaceRuleForBotRequest(false));
        var afterLock = (await Send<List<BotRuleResponse>>(client.Get($"{bot}/rules"), HttpStatusCode.OK)).Single();

        off.OffHere.Should().BeTrue();
        onBot.OffHere.Should().BeTrue();
        onOther.OffHere.Should().BeFalse("the rule is off for one bot only");
        onOther.OffFor.Should().BeEmpty("a bot's rule list, which any member reads, never names the other bots a rule is off for");
        onBot.OffFor.Should().BeEmpty();
        inSettings.OffFor.Should().Equal([botId]);
        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Be(RuleService.LockedForAllBots);
        afterLock.Should().Match<BotRuleResponse>(listed => listed.Locked && !listed.OffHere, "locking the rule switched it back on for the bot");
    }

    #endregion

    #region Access

    [Fact]
    public async Task Only_owners_and_admins_reach_the_rules_for_all_bots()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var asOwner = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var bot = await NewBot(asOwner, alice.SpaceId);
        var rules = $"{Space(alice.SpaceId)}/rules";
        var rule = await Send<BotRuleResponse>(asOwner.Post(rules, AskBeforeWrites()), HttpStatusCode.Created);

        (await asMember.Get(rules)).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Get($"{rules}/options")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Post(rules, NoKeys())).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Put($"{rules}/{rule.Id}", AskBeforeWrites() with { Enabled = false })).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Delete($"{rules}/{rule.Id}")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Put($"{bot}/space-rules/{rule.Id}", new SpaceRuleForBotRequest(false))).StatusCode.Should().Be(HttpStatusCode.Forbidden);
    }

    [Fact]
    public async Task One_space_never_sees_or_changes_another_spaces_rules_for_all_bots()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedPerson("bob");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asBob = await SignIn(bob.Email, bob.Password);
        var bobsBot = await NewBot(asBob, bob.SpaceId);
        var rule = await Send<BotRuleResponse>(asAlice.Post($"{Space(alice.SpaceId)}/rules", AskBeforeWrites()), HttpStatusCode.Created);

        var listed = await Send<List<BotRuleResponse>>(asBob.Get($"{Space(bob.SpaceId)}/rules"), HttpStatusCode.OK);
        var onBobsBot = await Send<List<BotRuleResponse>>(asBob.Get($"{bobsBot}/rules"), HttpStatusCode.OK);
        var changed = await asBob.Put($"{Space(bob.SpaceId)}/rules/{rule.Id}", AskBeforeWrites() with { Enabled = false });
        var removed = await asBob.Delete($"{Space(bob.SpaceId)}/rules/{rule.Id}");
        var switched = await asBob.Put($"{bobsBot}/space-rules/{rule.Id}", new SpaceRuleForBotRequest(false));

        listed.Should().BeEmpty();
        onBobsBot.Should().BeEmpty();
        changed.StatusCode.Should().Be(HttpStatusCode.NotFound);
        removed.StatusCode.Should().Be(HttpStatusCode.NotFound);
        switched.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await Send<List<BotRuleResponse>>(asAlice.Get($"{Space(alice.SpaceId)}/rules"), HttpStatusCode.OK)).Should().ContainSingle()
            .Which.Enabled.Should().BeTrue();
    }

    #endregion

    #region Test Setup

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static BotRuleBody AskBeforeWrites() =>
        new("Ask before anything that writes", true, "before_tool", "ask", [new("tool_kind") { ToolKinds = ["write", "critical"] }]);

    private static BotRuleBody NoKeys() =>
        new("No keys in replies", true, "before_reply", "redact", [new("text_holds") { Builtin = "key" }]);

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

    /// <summary>A new bot on a new connection. Returns the bot's address under the API.</summary>
    private static async Task<string> NewBot(ApiClient client, Guid spaceId, string name = "Helper")
    {
        var connection = await Send<ModelConnectionSummary>(
            client.Post($"{Space(spaceId)}/model-connections", new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, $"For {name}", null, null, "scripted")),
            HttpStatusCode.Created);
        var bot = await Send<BotSummary>(client.Post($"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection.Id, null)), HttpStatusCode.Created);
        return $"{Space(spaceId)}/bots/{bot.Id}";
    }

    #endregion
}
