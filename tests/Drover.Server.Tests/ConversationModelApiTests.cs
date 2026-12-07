namespace Drover.Server.Tests;

/// <summary>
/// Choosing the model a conversation answers with, end to end over real PostgreSQL: the real worker and agent runtime
/// inside the server, with the scripted model in place of a provider. A bot's allowance is the models on its own
/// model connection, narrowed by the space's cost limits.
/// </summary>
public sealed class ConversationModelApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string BotModel = "scripted";

    // The efforts are out of order on purpose: a list is read in the order of the shared level list, not the catalog's.
    private static readonly ModelCapabilities thinkingModel = new()
    {
        Reasoning = true,
        ReasoningEfforts = ["max", "high", "low", "medium"],
        WebSearch = true,
    };

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    private readonly FakeModelSignIn signIn = new(FakeModelSignIn.OpenKind, isPersonalPlan: false);

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.OpenKind));
        services.AddSingleton<IModelSignIn>(signIn);
    }

    #endregion

    #region Choosing

    [Fact]
    public async Task Picking_a_model_makes_the_next_run_answer_with_it_and_each_reply_names_its_model()
    {
        script = new ScriptedModel([new TextOutput("Hard answer.")], [new TextOutput("Plain answer.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, BotModel, "Scripted");
        await SeedModel(alice, bot.ModelConnectionId, "stronger", "Stronger", new ModelPricing { InputPerMillion = 3, OutputPerMillion = 15 });
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var before = await GetFor<ConversationModelChoice>(client, $"{path}/models");
        var chosen = await PutFor<ConversationModelChoice>(client, $"{path}/model", new ChooseModelRequest("stronger"));
        var first = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("A hard one."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, first.Run.Id)).Status.Should().Be("completed");
        var back = await PutFor<ConversationModelChoice>(client, $"{path}/model", new ChooseModelRequest(null));
        var second = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("An easy one."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, second.Run.Id)).Status.Should().Be("completed");
        var messages = await GetFor<List<MessageResponse>>(client, $"{path}/messages");
        var metered = await MeteredModels(alice, first.Run.Id);

        before.Should().Match<ConversationModelChoice>(choice => choice.BotModel == BotModel && choice.BotModelName == "Scripted" && choice.Chosen == null);
        before.Models.Select(option => option.Model).Should().Equal(BotModel, "stronger");
        chosen.Chosen.Should().Be("stronger");
        back.Chosen.Should().BeNull("choosing nothing goes back to the bot's own model");
        model!.ModelsAsked.Should().Equal("stronger", BotModel);
        messages.Where(message => message.Role == "assistant").Select(message => message.Model).Should().Equal("stronger", BotModel);
        messages.Where(message => message.Role == "user").Should().OnlyContain(message => message.Model == null);
        metered.Should().Equal(["stronger"], "the run's usage is counted against the chosen model");
        (await GetFor<BotSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}")).Model.Should().Be(BotModel, "the bot keeps its own model");
    }

    [Fact]
    public async Task Choosing_the_bots_own_model_stores_no_choice()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var chosen = await PutFor<ConversationModelChoice>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/model", new ChooseModelRequest($" {BotModel} "));

        chosen.Should().Match<ConversationModelChoice>(choice => choice.Chosen == null && choice.BotModelName == BotModel);
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
    }

    [Fact]
    public async Task An_opted_in_picker_lists_every_connection_and_routes_a_duplicate_model_id_through_the_chosen_one()
    {
        script = new ScriptedModel([new TextOutput("Other answer.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateConnection(client, alice.SpaceId, "Other provider");
        await SeedModel(alice, bot.ModelConnectionId, "shared", "Shared on bot provider");
        await SeedModel(alice, other.Id, "shared", "Shared on other provider");
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var legacy = await GetFor<ConversationModelChoice>(client, $"{path}/models");
        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");
        var chosen = await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("shared", other.Id));
        var sent = await PostFor<SendMessageResponse>(
            client,
            $"{path}/messages",
            new SendMessageRequest("Use the other one."),
            HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sent.Run.Id)).Status.Should().Be("completed");

        legacy.Models.Should().ContainSingle(option => option.Model == "shared");
        legacy.Models.Should().OnlyContain(option => option.ConnectionId == null && option.Provider == null);
        listed.BotModelConnectionId.Should().Be(bot.ModelConnectionId);
        listed.Models.Where(option => option.Model == "shared").Select(option => option.ConnectionId)
            .Should().BeEquivalentTo([bot.ModelConnectionId, other.Id]);
        listed.Models.Single(option => option.ConnectionId == other.Id && option.Model == "shared").Provider
            .Should().Be("Other provider");
        chosen.Should().Match<ConversationModelChoice>(choice =>
            choice.Chosen == "shared" && choice.ChosenConnectionId == other.Id);
        (await StoredChoice(alice, thread.Id)).Should().Be(("shared", (Guid?)other.Id));
        (await MeteredConnections(alice, sent.Run.Id)).Should().Equal((Guid?)other.Id);

        var shownToLegacyClient = await GetFor<ConversationModelChoice>(client, $"{path}/models");
        shownToLegacyClient.Chosen.Should().Be("shared");
        shownToLegacyClient.Models.Should().ContainSingle(option => option.Model == "shared");
        shownToLegacyClient.Models.Single(option => option.Model == "shared").Name
            .Should().Be("Shared on other provider (Other provider)");

        await PutFor<ConversationModelChoice>(client, $"{path}/model", new ChooseModelRequest(null));
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));

        await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("shared", bot.ModelConnectionId));
        (await StoredChoice(alice, thread.Id)).Should().Be(("shared", (Guid?)bot.ModelConnectionId));
    }

    [Fact]
    public async Task A_legacy_picker_can_show_and_reset_a_cross_provider_choice_with_the_bots_default_model_id()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateConnection(client, alice.SpaceId, "Other provider");
        await SeedModel(alice, other.Id, BotModel, "Default id on other provider");
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest(BotModel, other.Id));
        var sameIdShownToLegacyClient = await GetFor<ConversationModelChoice>(client, $"{path}/models");
        var oldClientRows = sameIdShownToLegacyClient.Models
            .Where(option => option.Model != sameIdShownToLegacyClient.BotModel)
            .ToList();
        sameIdShownToLegacyClient.Chosen.Should().NotBe(BotModel, "the old client filters the bot model id");
        oldClientRows.Should().ContainSingle().Which.Name.Should().Be("Default id on other provider (Other provider)");
        oldClientRows.Single().Model.Should().Be(sameIdShownToLegacyClient.Chosen);

        await PutFor<ConversationModelChoice>(client, $"{path}/model", new ChooseModelRequest(null));
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
    }

    [Fact]
    public async Task A_working_reply_keeps_its_provider_until_it_finishes()
    {
        script = new ScriptedModel([new TextOutput("Thinking"), new PauseOutput()]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateConnection(client, alice.SpaceId, "Other");
        await SeedModel(alice, other.Id, "other", "Other");
        await SeedModel(alice, other.Id, "gone", "Gone", state: AvailabilityState.Missing);
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";
        await SetStoredChoice(alice, thread.Id, "gone", other.Id);
        var sent = await PostFor<SendMessageResponse>(
            client,
            $"{path}/messages",
            new SendMessageRequest("Wait."),
            HttpStatusCode.Accepted);
        await script.Paused.WaitAsync(patience, Token);

        var changed = await client.Put(
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("other", other.Id));
        await client.Post($"{Space(alice.SpaceId)}/runs/{sent.Run.Id}/cancel", null);

        changed.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await changed.Content.ReadAsStringAsync(Token)).Should().Contain("finish before changing its model provider");
        (await StoredChoice(alice, thread.Id)).Should().Be(("gone", (Guid?)other.Id));
    }

    #endregion

    #region Refusals

    [Fact]
    public async Task A_model_outside_the_bots_allowance_is_refused()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateConnection(client, alice.SpaceId, "Other");
        await SeedModel(alice, other.Id, "elsewhere", "Elsewhere");
        await SeedModel(alice, bot.ModelConnectionId, "gone", "Gone", state: AvailabilityState.Missing);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var unknown = await client.Put($"{path}/model", new ChooseModelRequest("invented"));
        var onAnotherConnection = await client.Put($"{path}/model", new ChooseModelRequest("elsewhere"));
        var noLongerOffered = await client.Put($"{path}/model", new ChooseModelRequest("gone"));
        var tooLong = await client.Put($"{path}/model", new ChooseModelRequest(new string('m', 201)));
        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models");

        foreach (var refused in new[] { unknown, onAnotherConnection, noLongerOffered, tooLong })
        {
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, await refused.Content.ReadAsStringAsync(Token));
        }

        (await unknown.Content.ReadAsStringAsync(Token)).Should().Contain("not one of the models on the bot's model connection");
        listed.Models.Should().BeEmpty("the other connection's model and the missing one are not the bot's to use");
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
    }

    [Fact]
    public async Task An_all_connections_choice_still_refuses_another_spaces_connection_and_a_voice_only_model()
    {
        var alice = await SeedPerson("alice");
        var outsider = await SeedPerson("outsider");
        var client = await SignIn(alice);
        var outsiderClient = await SignIn(outsider);
        var bot = await CreateBot(client, alice.SpaceId);
        var otherSpaceConnection = await CreateConnection(outsiderClient, outsider.SpaceId, "Outside");
        var voice = await CreateConnection(client, alice.SpaceId, "Voice");
        await SeedModel(alice, voice.Id, "spoken", "Spoken", traits: ["voice-only"]);
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var outside = await client.Put(
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("scripted", otherSpaceConnection.Id));
        var voiceOnly = await client.Put(
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("spoken", voice.Id));
        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");

        outside.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        voiceOnly.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        listed.Models.Should().NotContain(option => option.ConnectionId == voice.Id && option.Model == "spoken");
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
    }

    [Fact]
    public async Task A_personal_sign_in_connection_is_offered_only_to_the_person_signed_in_to_it()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var personalConnectionId = await SeedPersonalConnection(alice);
        List<ConversationModelCandidate> aliceModels = [];
        List<ConversationModelCandidate> memberModels = [];
        ConversationModelSelection? memberSelection = null;

        await InSpace(alice, async services =>
        {
            var storedBot = (await services.GetRequiredService<BotRepository>().FindBot(bot.Id, Token))!;
            aliceModels = await services.GetRequiredService<ConversationModels>()
                .ListAllowedAcrossConnections(storedBot, Token);
        });
        await InSpace((member.Email, member.Password, member.UserId, alice.SpaceId), async services =>
        {
            var storedBot = (await services.GetRequiredService<BotRepository>().FindBot(bot.Id, Token))!;
            var thread = new ChatThread { Model = "personal", ModelConnectionId = personalConnectionId };
            var choices = services.GetRequiredService<ConversationModels>();
            memberModels = await choices.ListAllowedAcrossConnections(storedBot, Token);
            memberSelection = await choices.SelectionFor(thread, storedBot, Token);
        });

        aliceModels.Should().ContainSingle(candidate => candidate.Entry.ModelConnectionId == personalConnectionId);
        memberModels.Should().NotContain(candidate => candidate.Entry.ModelConnectionId == personalConnectionId);
        memberSelection.Should().Be(new ConversationModelSelection(bot.ModelConnectionId, bot.Model));
    }

    [Fact]
    public async Task ListAllowedAcrossConnections_includes_other_connected_providers_when_bot_has_provider_specific_settings()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SetModelSettings(alice, bot.Id, new ModelSettings
        {
            MaxOutputTokens = 1_000,
            ReasoningEffort = "high",
            WebSearch = WebSearchMode.On,
            StructuredOutput = true,
        });
        await SeedModel(alice, bot.ModelConnectionId, "home-model", "Home model");
        var other = await CreateConnection(client, alice.SpaceId, "Other provider");
        await SeedModel(alice, other.Id, "elsewhere", "Elsewhere");
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");

        listed.Models.Should().Contain(option => option.ConnectionId == bot.ModelConnectionId && option.Model == "home-model");
        listed.Models.Should().Contain(option => option.ConnectionId == other.Id && option.Model == "elsewhere");
    }

    [Fact]
    public async Task A_model_cross_provider_is_offered_and_the_bots_incompatible_settings_are_dropped_for_the_run()
    {
        script = new ScriptedModel([new TextOutput("{}")], [new TextOutput("{}")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SetModelSettings(alice, bot.Id, new ModelSettings
        {
            MaxOutputTokens = 1_000,
            ReasoningEffort = "high",
            WebSearch = WebSearchMode.On,
            StructuredOutput = true,
        });
        var other = await CreateConnection(client, alice.SpaceId, "Other");
        await SeedModel(alice, other.Id, "incompatible", "Incompatible", capabilities: new ModelCapabilities
        {
            MaxOutputTokens = 500,
        });
        await SeedModel(alice, other.Id, "compatible", "Compatible", capabilities: new ModelCapabilities
        {
            MaxOutputTokens = 2_000,
            Reasoning = true,
            ReasoningEfforts = ["high"],
            WebSearch = true,
            StructuredOutput = true,
        });
        var thread = await PostFor<ThreadSummary>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads",
            new CreateThreadRequest(null),
            HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");
        var incompatible = await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("incompatible", other.Id));
        var incompatibleRun = await PostFor<SendMessageResponse>(
            client,
            $"{path}/messages",
            new SendMessageRequest("Use the incompatible model."),
            HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, incompatibleRun.Run.Id)).Status.Should().Be("completed");

        listed.Models.Should().Contain(option => option.ConnectionId == other.Id && option.Model == "incompatible");
        listed.Models.Should().Contain(option => option.ConnectionId == other.Id && option.Model == "compatible");
        incompatible.Chosen.Should().Be("incompatible");
        (await MeteredConnections(alice, incompatibleRun.Run.Id)).Should().Equal((Guid?)other.Id);

        var compatible = await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("compatible", other.Id));
        var compatibleRun = await PostFor<SendMessageResponse>(
            client,
            $"{path}/messages",
            new SendMessageRequest("Use the compatible model."),
            HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, compatibleRun.Run.Id)).Status.Should().Be("completed");

        compatible.Should().Match<ConversationModelChoice>(choice =>
            choice.Chosen == "compatible" && choice.ChosenConnectionId == other.Id);
        (await MeteredConnections(alice, compatibleRun.Run.Id)).Should().Equal((Guid?)other.Id);
        model!.SettingsUsed.Should().HaveCount(2);
        model.SettingsUsed[0].MaxOutputTokens.Should().BeNull("the model cannot write that many tokens");
        model.SettingsUsed[0].ReasoningEffort.Should().BeNull("the model offers no reasoning efforts");
        model.SettingsUsed[0].WebSearch.Should().Be(WebSearchMode.Off, "the model has no built-in web search");
        model.SettingsUsed[0].StructuredOutput.Should().BeFalse("the model has no structured output");
        model.SettingsUsed[1].MaxOutputTokens.Should().Be(1_000);
        model.SettingsUsed[1].ReasoningEffort.Should().Be("high");
        model.SettingsUsed[1].WebSearch.Should().Be(WebSearchMode.On);
        model.SettingsUsed[1].StructuredOutput.Should().BeTrue();

        await InSpace(alice, async services =>
        {
            var stored = await services.GetRequiredService<DroverDbContext>().Bots
                .SingleAsync(candidate => candidate.Id == bot.Id, Token);
            stored.ModelSettings.MaxOutputTokens.Should().Be(1_000);
            stored.ModelSettings.ReasoningEffort.Should().Be("high");
            stored.ModelSettings.WebSearch.Should().Be(WebSearchMode.On);
            stored.ModelSettings.StructuredOutput.Should().BeTrue();
        });
    }

    [Fact]
    public async Task A_model_that_could_cost_more_than_the_space_allows_is_refused_and_a_lower_limit_undoes_an_earlier_choice()
    {
        script = new ScriptedModel([new TextOutput("Answered.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        // The space lets a run use 5,000,000 tokens, so $15 a million is $75 at most: inside the server's $100. $40 is $200.
        await SetSpaceSettings(alice, new SpaceSettings { MaxTokensPerRun = 5_000_000 });
        await SeedModel(alice, bot.ModelConnectionId, "fits", "Fits", new ModelPricing { InputPerMillion = 3, OutputPerMillion = 15 });
        await SeedModel(alice, bot.ModelConnectionId, "dear", "Dear", new ModelPricing { InputPerMillion = 40, OutputPerMillion = 10 });
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var dear = await client.Put($"{path}/model", new ChooseModelRequest("dear"));
        var fits = await PutFor<ConversationModelChoice>(client, $"{path}/model", new ChooseModelRequest("fits"));

        // The space lowers what a run tree may cost to $50: the choice made under the server's limit no longer fits.
        await SetSpaceSettings(alice, new SpaceSettings { MaxTokensPerRun = 5_000_000, MaxDelegationTreeCostCents = 5_000 });
        var narrowed = await GetFor<ConversationModelChoice>(client, $"{path}/models");
        var again = await client.Put($"{path}/model", new ChooseModelRequest("fits"));
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Hello"), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sent.Run.Id)).Status.Should().Be("completed");
        var reply = (await GetFor<List<MessageResponse>>(client, $"{path}/messages")).Last(message => message.Role == "assistant");

        dear.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await dear.Content.ReadAsStringAsync(Token)).Should().Contain("could cost more in one run than this space lets a run cost");
        fits.Chosen.Should().Be("fits");
        fits.Models.Select(option => option.Model).Should().Equal("fits");
        narrowed.Chosen.Should().BeNull("a choice the space's limits no longer allow is not in force");
        narrowed.Models.Should().BeEmpty();
        again.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        model!.ModelsAsked.Should().Equal(BotModel);
        reply.Model.Should().Be(BotModel, "the run answers with the bot's own model");
    }

    [Fact]
    public async Task A_bots_lower_token_limit_lets_a_dearer_model_fit()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "dear", "Dear", new ModelPricing { InputPerMillion = 40, OutputPerMillion = 10 });
        await SetRunLimits(alice, bot.Id, new RunLimits { MaxTokens = 1_000_000 });
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var chosen = await PutFor<ConversationModelChoice>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/model", new ChooseModelRequest("dear"));

        chosen.Chosen.Should().Be("dear", "a run of this bot can use at most a million tokens, so $40 at most");
    }

    [Fact]
    public async Task With_no_token_limit_any_priced_model_can_be_chosen()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "dear", "Dear", new ModelPricing { InputPerMillion = 400, OutputPerMillion = 100 });
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var chosen = await PutFor<ConversationModelChoice>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/model", new ChooseModelRequest("dear"));

        chosen.Chosen.Should().Be("dear", "no token limit means the price cannot bound a run, so the run's cost limit stops it instead");
    }

    [Fact]
    public async Task Only_someone_who_can_see_the_conversation_can_read_or_choose_its_model()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Admin);
        var outsider = await SeedPerson("outsider");
        var client = await SignIn(alice);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "stronger", "Stronger");
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        (await asMember.Get($"{path}/models")).StatusCode.Should().Be(HttpStatusCode.NotFound, "a private conversation is not found, even by an admin");
        (await asMember.Put($"{path}/model", new ChooseModelRequest("stronger"))).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Get($"{Space(outsider.SpaceId)}/threads/{thread.Id}/models")).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asOutsider.Put($"{Space(outsider.SpaceId)}/threads/{thread.Id}/model", new ChooseModelRequest("stronger"))).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
    }

    #endregion

    #region Conversation Options

    [Fact]
    public async Task Conversation_models_list_each_models_efforts_web_search_and_favorite()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "plain", "Plain");
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";
        var star = await client.Put(
            $"{Space(alice.SpaceId)}/model-favorites",
            new SetModelFavoriteRequest(bot.ModelConnectionId, "thinker", true));

        var listed = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");

        star.StatusCode.Should().Be(HttpStatusCode.NoContent);
        var thinker = listed.Models.Single(option => option.Model == "thinker");
        thinker.ReasoningEfforts.Should().Equal("low", "medium", "high", "max");
        thinker.WebSearch.Should().BeTrue();
        thinker.Favorite.Should().BeTrue();
        thinker.KindName.Should().Be("Scripted model");
        var plain = listed.Models.Single(option => option.Model == "plain");
        (plain.ReasoningEfforts ?? []).Should().BeEmpty();
        plain.WebSearch.Should().BeFalse();
        plain.Favorite.Should().BeFalse();
        listed.ReasoningEffort.Should().BeNull();
        listed.WebSearch.Should().BeNull();
        listed.BotReasoningEffort.Should().BeNull();
        listed.BotWebSearch.Should().Be("off");
        listed.Unavailable.Should().BeEmpty();
    }

    [Fact]
    public async Task Conversation_models_name_a_connection_the_person_must_sign_in_to()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var personalId = await SeedPersonalConnection(alice);
        var disabled = await CreateConnection(client, alice.SpaceId, "Paused provider");
        await SeedModel(alice, disabled.Id, "paused", "Paused");
        await InSpace(alice, async services =>
            (await services.GetRequiredService<DroverDbContext>().ModelConnections
                .SingleAsync(row => row.Id == disabled.Id, Token)).Status = ConnectionStatus.Disabled);
        var asMember = NewClient();
        await asMember.SignIn(member.Email, member.Password);
        var thread = await PostFor<ThreadSummary>(asMember, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var forMember = await GetFor<ConversationModelChoice>(asMember, $"{Space(alice.SpaceId)}/threads/{thread.Id}/models?allConnections=true");

        forMember.Models.Should().NotContain(option => option.ConnectionId == personalId, "its models are not choosable rows");
        forMember.Models.Should().NotContain(option => option.ConnectionId == disabled.Id);
        forMember.Unavailable.Should().HaveCount(2, "every connection the person cannot use is listed, none is hidden");
        var signIn = forMember.Unavailable.Single(connection => connection.ConnectionId == personalId);
        signIn.Name.Should().Be("Personal provider");
        signIn.Problem.Should().Be("Sign in to Personal provider before using its models.");
        signIn.Action.Should().Be("sign-in");
        var paused = forMember.Unavailable.Single(connection => connection.ConnectionId == disabled.Id);
        paused.Problem.Should().Be("The model connection Paused provider is disabled.");
        paused.Action.Should().Be("manage");
    }

    [Fact]
    public async Task Choosing_a_model_with_an_effort_stores_it_and_the_next_run_sends_it()
    {
        script = new ScriptedModel([new TextOutput("Thought about it.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";

        var chosen = await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("thinker", bot.ModelConnectionId, "high", "on"));
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Think."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sent.Run.Id)).Status.Should().Be("completed");

        chosen.Should().Match<ConversationModelChoice>(choice =>
            choice.Chosen == "thinker" && choice.ReasoningEffort == "high" && choice.WebSearch == "on");
        (await StoredOptions(alice, thread.Id)).Should().Be(("high", "on"));
        model!.ModelsAsked.Should().Equal("thinker");
        model.SettingsUsed.Should().ContainSingle().Which.Should().Match<ModelSettings>(settings =>
            settings.ReasoningEffort == "high" && settings.WebSearch == WebSearchMode.On);
    }

    [Fact]
    public async Task Choosing_an_effort_in_another_casing_stores_the_models_own_word()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/model?allConnections=true";

        var chosen = await PutFor<ConversationModelChoice>(client, path, new ChooseModelRequest("thinker", bot.ModelConnectionId, " HIGH "));

        chosen.ReasoningEffort.Should().Be("high");
        (await StoredOptions(alice, thread.Id)).ReasoningEffort.Should().Be("high", "the stored and sent word is the model's own, whatever case was typed");
    }

    [Fact]
    public async Task Choosing_an_effort_the_model_does_not_take_is_refused_with_a_sentence()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "plain", "Plain");
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/model?allConnections=true";
        var connection = bot.ModelConnectionId;

        var plainEffort = await client.Put(path, new ChooseModelRequest("plain", connection, "high"));
        var missingEffort = await client.Put(path, new ChooseModelRequest("thinker", connection, "minimal"));
        var plainSearch = await client.Put(path, new ChooseModelRequest("plain", connection, null, "on"));
        var badWord = await client.Put(path, new ChooseModelRequest("thinker", connection, null, "sometimes"));
        var plainOff = await client.Put(path, new ChooseModelRequest("plain", connection, "", "off"));

        foreach (var refused in new[] { plainEffort, missingEffort, plainSearch, badWord })
        {
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        }

        (await plainEffort.Content.ReadAsStringAsync(Token)).Should().Contain("Plain has no reasoning effort to set.");
        (await missingEffort.Content.ReadAsStringAsync(Token))
            .Should().Contain("Thinker takes these reasoning efforts: low, medium, high, max.");
        (await plainSearch.Content.ReadAsStringAsync(Token)).Should().Contain("Plain has no built-in web search.");
        (await badWord.Content.ReadAsStringAsync(Token)).Should().Contain("Web search is off, automatic or on.");
        plainOff.StatusCode.Should().Be(HttpStatusCode.OK, "off and the model's default are always accepted");
        (await StoredOptions(alice, thread.Id)).Should().Be(("", "off"), "a refusal changes nothing");
    }

    [Fact]
    public async Task An_effort_on_the_bots_own_model_applies_to_this_conversation_only()
    {
        script = new ScriptedModel([new TextOutput("One.")], [new TextOutput("Two.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, BotModel, "Scripted", capabilities: thinkingModel);
        var first = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var second = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);

        var chosen = await PutFor<ConversationModelChoice>(
            client,
            $"{Space(alice.SpaceId)}/threads/{first.Id}/model?allConnections=true",
            new ChooseModelRequest(null, null, "low"));
        var sentFirst = await PostFor<SendMessageResponse>(client, $"{Space(alice.SpaceId)}/threads/{first.Id}/messages", new SendMessageRequest("Low."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sentFirst.Run.Id)).Status.Should().Be("completed");
        var sentSecond = await PostFor<SendMessageResponse>(client, $"{Space(alice.SpaceId)}/threads/{second.Id}/messages", new SendMessageRequest("Plain."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sentSecond.Run.Id)).Status.Should().Be("completed");

        chosen.Chosen.Should().BeNull("the bot keeps its own model");
        chosen.ReasoningEffort.Should().Be("low");
        (await StoredChoice(alice, first.Id)).Should().Be((null, null));
        model!.SettingsUsed.Select(settings => settings.ReasoningEffort).Should().Equal("low", null);
        await InSpace(alice, async services =>
        {
            var stored = await services.GetRequiredService<DroverDbContext>().Bots.SingleAsync(row => row.Id == bot.Id, Token);
            stored.ModelSettings.ReasoningEffort.Should().BeNull("the bot's stored settings never change");
        });
    }

    [Fact]
    public async Task Choosing_the_bots_default_clears_the_conversations_model_and_options()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/model?allConnections=true";
        await PutFor<ConversationModelChoice>(client, path, new ChooseModelRequest("thinker", bot.ModelConnectionId, "high", "on"));

        var reset = await PutFor<ConversationModelChoice>(client, path, new ChooseModelRequest(null));

        reset.Should().Match<ConversationModelChoice>(choice =>
            choice.Chosen == null && choice.ChosenConnectionId == null && choice.ReasoningEffort == null && choice.WebSearch == null);
        (await StoredChoice(alice, thread.Id)).Should().Be((null, null));
        (await StoredOptions(alice, thread.Id)).Should().Be((null, null));
    }

    [Fact]
    public async Task Model_default_effort_and_following_the_bot_stay_apart_on_the_wire()
    {
        script = new ScriptedModel([new TextOutput("Default.")], [new TextOutput("Bot's.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, BotModel, "Scripted", capabilities: thinkingModel);
        await SetModelSettings(alice, bot.Id, new ModelSettings { ReasoningEffort = "high" });
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";
        var web = new JsonSerializerOptions(JsonSerializerDefaults.Web);

        var modelDefault = await client.Put($"{path}/model?allConnections=true", new ChooseModelRequest(null, null, ""));
        var modelDefaultBody = await modelDefault.Content.ReadAsStringAsync(Token);
        var storedDefault = await StoredOptions(alice, thread.Id);
        var first = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Default."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, first.Run.Id)).Status.Should().Be("completed");
        var followBot = await client.Put($"{path}/model?allConnections=true", new ChooseModelRequest(null));
        var followBotBody = await followBot.Content.ReadAsStringAsync(Token);
        var second = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Bot's."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, second.Run.Id)).Status.Should().Be("completed");

        JsonSerializer.Serialize(new ChooseModelRequest(null, null, "", null), web)
            .Should().Contain("\"reasoningEffort\":\"\"").And.Contain("\"webSearch\":null");
        JsonSerializer.Serialize(new ChooseModelRequest(null), web).Should().Contain("\"reasoningEffort\":null");
        modelDefaultBody.Should().Contain("\"reasoningEffort\":\"\"", "an empty effort is the model's own default, not the bot's");
        storedDefault.Should().Be(("", null));
        followBotBody.Should().Contain("\"reasoningEffort\":null");
        followBotBody.Should().Contain("\"botReasoningEffort\":\"high\"");
        model!.SettingsUsed.Select(settings => settings.ReasoningEffort).Should().Equal([null, "high"], "empty sends no effort and null follows the bot");
    }

    [Fact]
    public async Task An_effort_on_the_bots_own_model_is_checked_against_the_bots_model()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, BotModel, "Scripted", capabilities: new ModelCapabilities { Reasoning = true, ReasoningEfforts = ["low"] });
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}/model?allConnections=true";

        var tooHigh = await client.Put(path, new ChooseModelRequest(null, null, "high"));
        var trimmedBotModel = await client.Put(path, new ChooseModelRequest($" {BotModel} ", bot.ModelConnectionId, "high"));
        var other = await client.Put(path, new ChooseModelRequest("thinker", bot.ModelConnectionId, "high"));
        var fits = await client.Put(path, new ChooseModelRequest(null, null, "low"));

        tooHigh.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await tooHigh.Content.ReadAsStringAsync(Token)).Should().Contain("Scripted takes these reasoning efforts: low.");
        trimmedBotModel.StatusCode.Should().Be(HttpStatusCode.BadRequest, "the bot's own model, however written, is the one checked");
        other.StatusCode.Should().Be(HttpStatusCode.OK, "a chosen model is checked against itself, not the bot's");
        fits.StatusCode.Should().Be(HttpStatusCode.OK);
        (await StoredOptions(alice, thread.Id)).Should().Be(("low", null));
    }

    [Fact]
    public async Task Older_single_connection_clients_get_the_same_answer_as_before()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var other = await CreateConnection(client, alice.SpaceId, "Other provider");
        await SeedModel(alice, other.Id, "elsewhere", "Elsewhere");
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        await client.Put($"{Space(alice.SpaceId)}/model-favorites", new SetModelFavoriteRequest(bot.ModelConnectionId, "thinker", true));

        var legacy = await GetFor<ConversationModelChoice>(client, $"{Space(alice.SpaceId)}/threads/{thread.Id}/models");

        legacy.Models.Should().Equal([new ConversationModelOption("thinker", "Thinker")], "only the bot's own connection, with the four fields it always had");
        legacy.Unavailable.Should().BeEmpty();
        legacy.Should().Match<ConversationModelChoice>(choice =>
            choice.ReasoningEffort == null && choice.WebSearch == null && choice.BotModelConnectionId == null);
    }

    [Fact]
    public async Task A_stored_effort_the_model_no_longer_takes_is_dropped_for_the_run()
    {
        script = new ScriptedModel([new TextOutput("Dropped.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await SeedModel(alice, bot.ModelConnectionId, "thinker", "Thinker", capabilities: thinkingModel);
        var thread = await PostFor<ThreadSummary>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var path = $"{Space(alice.SpaceId)}/threads/{thread.Id}";
        await PutFor<ConversationModelChoice>(
            client,
            $"{path}/model?allConnections=true",
            new ChooseModelRequest("thinker", bot.ModelConnectionId, "high", "on"));

        // A catalog refresh narrows the model: it no longer takes high, and has no web search.
        await InSpace(alice, async services =>
            (await services.GetRequiredService<DroverDbContext>().ModelCatalog
                .SingleAsync(row => row.Model == "thinker", Token)).Capabilities =
                    new ModelCapabilities { Reasoning = true, ReasoningEfforts = ["low"] });
        var sent = await PostFor<SendMessageResponse>(client, $"{path}/messages", new SendMessageRequest("Think."), HttpStatusCode.Accepted);
        (await WaitForRun(client, alice.SpaceId, sent.Run.Id)).Status.Should().Be("completed");
        var shown = await GetFor<ConversationModelChoice>(client, $"{path}/models?allConnections=true");

        model!.SettingsUsed.Should().ContainSingle().Which.Should().Match<ModelSettings>(settings =>
            settings.ReasoningEffort == null && settings.WebSearch == WebSearchMode.Off);
        shown.ReasoningEffort.Should().Be("high", "the stored choice is kept; only the run drops it");
        shown.Models.Single().ReasoningEfforts.Should().Equal("low");
    }

    #endregion

    #region Protocol Fixtures

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var client = NewClient();
        (await client.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        return client;
    }

    private static Task<ModelConnectionSummary> CreateConnection(ApiClient client, Guid spaceId, string name = "Scripted") =>
        PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, name, null, null, BotModel),
            HttpStatusCode.Created);

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await CreateConnection(client, spaceId);
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    private Task SeedModel(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid connectionId,
        string modelId,
        string name,
        ModelPricing? pricing = null,
        AvailabilityState state = AvailabilityState.Available,
        string[]? traits = null,
        ModelCapabilities? capabilities = null) =>
        InSpace(person, services =>
        {
            services.GetRequiredService<DroverDbContext>().ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = modelId,
                DisplayName = name,
                Pricing = pricing ?? new(),
                Capabilities = capabilities ?? new(),
                Traits = traits ?? [],
                State = state,
                LastSeenAt = Time.GetUtcNow(),
            });
            return Task.CompletedTask;
        });

    private async Task<Guid> SeedPersonalConnection(
        (string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var connectionId = Guid.CreateVersion7();
        await InSpace(person, services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelConnections.Add(new ModelConnection
            {
                Id = connectionId,
                Name = "Personal provider",
                Kind = FakeModelSignIn.OpenKind,
                CredentialScope = CredentialScope.PerUser,
                Status = ConnectionStatus.Ready,
            });
            db.ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = "personal",
                DisplayName = "Personal",
                LastSeenAt = Time.GetUtcNow(),
            });
            db.ModelConnectionCredentials.Add(new ModelConnectionCredential
            {
                AudienceUserId = person.UserId,
                ModelConnectionId = connectionId,
                SecretId = Guid.CreateVersion7(),
                Status = ModelSignInStatus.Active,
            });
            return Task.CompletedTask;
        });
        return connectionId;
    }

    private Task SetSpaceSettings((string Email, string Password, Guid UserId, Guid SpaceId) person, SpaceSettings settings) =>
        InSpace(person, async services =>
        {
            var space = await services.GetRequiredService<DroverDbContext>().Spaces.SingleAsync(row => row.Id == person.SpaceId, Token);
            space.Settings = settings;
        });

    private Task SetRunLimits((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid botId, RunLimits limits) =>
        InSpace(person, async services =>
        {
            var bot = await services.GetRequiredService<DroverDbContext>().Bots.SingleAsync(row => row.Id == botId, Token);
            bot.RunLimits = limits;
        });

    private Task SetModelSettings(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid botId,
        ModelSettings settings) =>
        InSpace(person, async services =>
        {
            var bot = await services.GetRequiredService<DroverDbContext>().Bots.SingleAsync(row => row.Id == botId, Token);
            bot.ModelSettings = settings;
        });

    private Task SetStoredChoice(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid threadId,
        string model,
        Guid connectionId) =>
        InSpace(person, async services =>
        {
            var thread = await services.GetRequiredService<DroverDbContext>().Threads
                .SingleAsync(row => row.Id == threadId, Token);
            thread.Model = model;
            thread.ModelConnectionId = connectionId;
        });

    private async Task<(string? Model, Guid? ConnectionId)> StoredChoice(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid threadId)
    {
        (string?, Guid?) stored = default;
        await InSpace(person, async services =>
        {
            var thread = await services.GetRequiredService<DroverDbContext>().Threads
                .SingleAsync(row => row.Id == threadId, Token);
            stored = (thread.Model, thread.ModelConnectionId);
        });
        return stored;
    }

    private async Task<(string? ReasoningEffort, string? WebSearch)> StoredOptions(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid threadId)
    {
        (string?, string?) stored = default;
        await InSpace(person, async services =>
        {
            var thread = await services.GetRequiredService<DroverDbContext>().Threads
                .SingleAsync(row => row.Id == threadId, Token);
            stored = (thread.ReasoningEffort, thread.WebSearch);
        });
        return stored;
    }

    private async Task<List<Guid?>> MeteredConnections(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid runId)
    {
        List<Guid?> connections = [];
        await InSpace(person, async services =>
            connections = await services.GetRequiredService<DroverDbContext>().UsageRecords
                .Where(row => row.RunId == runId)
                .Select(row => row.ModelConnectionId)
                .Distinct()
                .ToListAsync(Token));
        return connections;
    }

    private async Task<List<string>> MeteredModels((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid runId)
    {
        List<string> models = [];
        await InSpace(person, async services =>
            models = await services.GetRequiredService<DroverDbContext>().UsageRecords
                .Where(row => row.RunId == runId)
                .Select(row => row.Model)
                .Distinct()
                .ToListAsync(Token));
        return models;
    }

    private async Task InSpace((string Email, string Password, Guid UserId, Guid SpaceId) person, Func<IServiceProvider, Task> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        await work(scope.ServiceProvider);
        await tenant.Commit(Token);
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body)
    {
        var response = await client.Put(path, body);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<RunSummary> WaitForRun(ApiClient client, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (run.Status is "completed" or "failed" or "cancelled")
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {runId} should finish; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    #endregion
}
