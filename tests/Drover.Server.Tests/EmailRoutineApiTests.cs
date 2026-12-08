namespace Drover.Server.Tests;

/// <summary>
/// A routine started by an email, over the in-process server and real PostgreSQL: the routine's address is made by
/// an owner or admin and shown once, the sender rule is a required choice, replacing the address answers with the new
/// one once, and a person who may not edit the bot is told nothing is there.
/// </summary>
public sealed class EmailRoutineApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string Prompt = "Read the invoice and tell me what it asks for.";

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings
    {
        get
        {
            var settings = new Dictionary<string, string?>(base.Settings)
            {
                ["InboundMail:Domain"] = "mail.example.test",
            };
            return settings;
        }
    }

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(
            _ => new ScriptedModelProvider(new ScriptedModel([new TextOutput("Read.")])));

    #endregion

    #region The Address

    [Fact]
    public async Task An_owner_makes_an_email_routine_reads_its_address_once_and_replaces_it_in_one_action()
    {
        var (client, _, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);

        var options = await GetFor<RoutineOptionsResponse>(client, $"{schedules}/options");
        var created = await client.Post(schedules, EmailBody("listed_senders", ["example.test"]));
        created.StatusCode.Should().Be(HttpStatusCode.Created, await created.Content.ReadAsStringAsync(Token));
        created.Headers.CacheControl?.NoStore.Should().BeTrue("the address is a secret and must not be kept");
        var made = (await created.Content.ReadFromJsonAsync<BotScheduleResponse>(Token))!;
        var listed = await GetFor<List<BotScheduleResponse>>(client, schedules);
        var rotated = await client.Post($"{schedules}/{made.Id}/email-address", null);
        rotated.StatusCode.Should().Be(HttpStatusCode.OK, await rotated.Content.ReadAsStringAsync(Token));
        rotated.Headers.CacheControl?.NoStore.Should().BeTrue("the new address is a secret and must not be kept");
        var replaced = (await rotated.Content.ReadFromJsonAsync<BotScheduleResponse>(Token))!;

        options.EmailDomain.Should().Be("mail.example.test");
        made.Trigger.Should().Be("email");
        made.NextRunAt.Should().BeNull("an email routine is never due");
        made.EmailAddress.Should().NotBeNullOrEmpty().And.EndWith("@mail.example.test", "the address is given once, when it is made");
        made.EmailSenderRule.Should().Be("listed_senders");
        made.EmailSenders.Should().Equal("example.test");
        listed.Should().ContainSingle().Which.EmailAddress.Should().BeNull("the address is never read again");
        replaced.EmailAddress.Should().NotBeNullOrEmpty().And.NotBe(made.EmailAddress);
    }

    [Fact]
    public async Task An_email_routine_needs_a_sender_rule_and_a_listed_rule_needs_a_sender()
    {
        var (client, _, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);

        var noRule = await client.Post(schedules, EmailBody(null, ["example.test"]));
        var emptyList = await client.Post(schedules, EmailBody("listed_senders", []));

        noRule.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        emptyList.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await noRule.Content.ReadAsStringAsync(Token)).Should().Contain("Choose who may start the routine");
        (await emptyList.Content.ReadAsStringAsync(Token)).Should().Contain("List at least one sender or domain");
    }

    #endregion

    #region Who May Edit The Routine

    [Fact]
    public async Task A_person_who_may_not_edit_the_bot_is_told_the_routine_is_not_there()
    {
        var (owner, _, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);
        var made = await PostFor<BotScheduleResponse>(owner, schedules, EmailBody("anyone", []), HttpStatusCode.Created);
        var (email, password, _) = await SeedMember(spaceId, "reader", MembershipRole.Member);
        var member = NewClient();
        (await member.SignIn(email, password)).EnsureSuccessStatusCode();

        var create = await member.Post(schedules, EmailBody("anyone", []));
        var replace = await member.Post($"{schedules}/{made.Id}/email-address", null);

        create.StatusCode.Should().Be(HttpStatusCode.NotFound);
        replace.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Private Methods

    private async Task<(ApiClient Client, Guid UserId, Guid SpaceId, Guid BotId)> SignedInOwner()
    {
        var (email, password, userId, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return (client, userId, spaceId, await CreateBot(client, spaceId));
    }

    private static BotScheduleBody EmailBody(string? rule, string[] senders) =>
        new(null, null, Prompt, "same_thread", true, "email",
            EmailSenderRule: rule, EmailSenders: senders);

    private static async Task<Guid> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(
            client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Read what comes in.", connection.Id, null), HttpStatusCode.Created);
        return bot.Id;
    }

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string Schedules(Guid spaceId, Guid botId) => $"{Space(spaceId)}/bots/{botId}/schedules";

    private static async Task<T> PostFor<T>(ApiClient client, string path, object? body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
