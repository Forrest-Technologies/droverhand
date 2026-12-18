namespace Drover.Server.Tests;

/// <summary>
/// The bot editor's API over real PostgreSQL: every part of a bot's definition, its tools and their grants, its
/// schedules, who may change them, and what the audit log keeps.
/// </summary>
public sealed class BotEditorTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    // Columns the server sets and no person edits, each with the reason. Everything else on a bot must be editable.
    private static readonly Dictionary<string, string> serverOwned = new()
    {
        [nameof(Bot.Id)] = "identity",
        [nameof(Bot.SpaceId)] = "the tenant, stamped by the database layer",
        [nameof(Bot.ParentBotId)] = "set once, when the bot is created; the editor does not move a bot",
        [nameof(Bot.Depth)] = "follows the parent",
        [nameof(Bot.CreatedByUserId)] = "provenance",
        [nameof(Bot.CreatedByBotId)] = "provenance",
        [nameof(Bot.Status)] = "changed by pause, resume, and remove, which have routes of their own",
        [nameof(Bot.HandleChosen)] = "recorded by the server from HandleFollowsName and from a handle that changed, never set directly",
    };

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    /// <summary>A sandbox provider for the server, when a test sets one before its first request.</summary>
    private MemorySandboxProvider? sandboxes;

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));

        if (sandboxes is not null)
        {
            services.AddSingleton<ISandboxProvider>(sandboxes);
            services.AddSandboxTools();
        }
    }

    #endregion

    #region Definition

    [Fact]
    public void Every_column_of_a_bot_has_a_path_through_the_api()
    {
        var columns = typeof(Bot).GetProperties().Select(property => property.Name).ToList();
        var editable = columns.Except(serverOwned.Keys).ToList();
        var request = typeof(UpdateBotRequest).GetProperties().Select(property => property.Name).ToList();
        var detail = typeof(BotDetail).GetProperties().Select(property => property.Name).ToList();

        serverOwned.Keys.Should().BeSubsetOf(columns, "a column that is gone needs no excuse");
        request.Should().Contain(editable, "every column a person may set is in the update request");
        detail.Should().Contain(columns.Except([nameof(Bot.SpaceId)]), "every column can be read back");
        Names<ModelSettingsBody>().Should().BeEquivalentTo(Names<ModelSettings>());
        Names<MemorySettingsBody>().Should().BeEquivalentTo(Names<MemorySettings>());
        Names<SandboxSettingsBody>().Should().BeEquivalentTo(Names<SandboxSettings>());
        Names<ScreenReaderBody>().Should().BeEquivalentTo(Names<ScreenReader>());
        Names<BuildLimitsBody>().Should().BeEquivalentTo(Names<BuildLimits>());
        Names<RunLimitsBody>().Should().BeEquivalentTo(Names<RunLimits>());
        // LiveFace is worked out by the server from the face ids, so it has no column of its own.
        Names<BotAvatarBody>().Except([nameof(BotAvatarBody.LiveFace)]).Concat([nameof(BotDetail.SimliFaceId), nameof(BotDetail.TalkingAvatarId)])
            .Should().BeEquivalentTo(Names<BotAvatar>());
        request.Should().Contain(nameof(BotDetail.SimliFaceId));
        request.Should().Contain(nameof(BotDetail.TalkingAvatarId));
        Names<BotVoiceBody>().Should().BeEquivalentTo(Names<BotVoice>());
    }

    [Fact]
    public async Task Every_editable_part_of_a_bot_is_stored_and_read_back()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateBot(client, alice.SpaceId, "Other");
        var second = await CreateConnection(client, alice.SpaceId, "Second");
        var fileId = await SeedFile(alice.SpaceId, alice.UserId, bot.Id);
        var simliFaceId = Guid.NewGuid();
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, second.Id, "seeing", new ModelCapabilities { Vision = true });
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, second.Id, "backup-model", new ModelCapabilities());
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, second.Id, "reader", new ModelCapabilities { TextToSpeech = true });
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, second.Id, "caller", new ModelCapabilities { RealtimeVoice = true });
        var untouched = await GetFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");
        var edit = new UpdateBotRequest(
            "Atlas",
            "atlas-prime",
            new BotAvatarBody("A1", fileId),
            "Plans trips and books nothing.",
            "Answer in one paragraph.",
            second.Id,
            "other-model",
            new ModelSettingsBody(0.4, 900, "high", "automatic", true, [new ModelFallbackBody(second.Id, "backup-model")], UseSpaceFallbacks: false),
            new MemorySettingsBody(true, "sliding_window", 60_000, 12, 300, 4000, 75),
            "named",
            new SandboxSettingsBody("allowlist", ["Example.com", "api.example.org"], 30, Desktop: true, new ScreenReaderBody(second.Id, " seeing ")),
            [other.Id],
            new BuildLimitsBody(3, 2),
            new RunLimitsBody(12, 400_000, 0),
            AcceptsBotRequests: false,
            SuggestRules: false,
            InitiativeAllowed: false,
            Voice: new BotVoiceBody(new VoiceChoiceBody(second.Id, "reader", " nova "), new VoiceChoiceBody(second.Id, "caller")),
            IgnoresSpaceInstructions: true)
        {
            SimliFaceId = simliFaceId.ToString(),
            ApprovalLevel = "risky",
        };

        var saved = await PutFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition", edit);
        var read = await GetFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");

        untouched.AcceptsBotRequests.Should().BeTrue();
        read.Should().BeEquivalentTo(saved);
        read.Should().BeEquivalentTo(
            new
            {
                edit.Name,
                edit.Handle,
                Avatar = edit.Avatar! with { LiveFace = true },
                SimliFaceId = (Guid?)simliFaceId,
                edit.DescriptionForBots,
                edit.Instructions,
                edit.ModelConnectionId,
                edit.Model,
                edit.ModelSettings,
                edit.MemorySettings,
                edit.SandboxPolicy,
                SandboxSettings = new SandboxSettingsBody("allowlist", ["example.com", "api.example.org"], 30, Desktop: true, new ScreenReaderBody(second.Id, "seeing")),
                edit.SandboxSharedWith,
                edit.BuildLimits,
                edit.RunLimits,
                AcceptsBotRequests = false,
                InitiativeAllowed = false,
                Voice = new BotVoiceBody(new VoiceChoiceBody(second.Id, "reader", "nova"), new VoiceChoiceBody(second.Id, "caller")),
                IgnoresSpaceInstructions = true,
                ApprovalLevel = "risky",
                Status = "active",
                Depth = 0,
                CreatedByUserId = (Guid?)alice.UserId,
            });

        // A bot uses one live avatar at a time. Exercise the second provider with a separate write and read.
        var definition = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<BotDetail>(client, definition, Nothing() with { TalkingAvatarId = "ava4" });
        var readWithTalkingAvatar = await GetFor<BotDetail>(client, definition);
        readWithTalkingAvatar.TalkingAvatarId.Should().Be("ava4");
        readWithTalkingAvatar.SimliFaceId.Should().BeNull();

        // Each part differs from what a new bot holds, so a part that was silently dropped fails here.
        // HandleFollowsName is how the client says the handle is not one a person chose. It is not stored.
        foreach (var part in typeof(UpdateBotRequest).GetProperties().Where(part => part.Name != nameof(UpdateBotRequest.HandleFollowsName)))
        {
            var readPart = typeof(BotDetail).GetProperty(part.Name)!;
            var updated = part.Name is nameof(UpdateBotRequest.TalkingAvatarId) ? readWithTalkingAvatar : read;
            JsonSerializer.Serialize(readPart.GetValue(updated)).Should()
                .NotBe(JsonSerializer.Serialize(readPart.GetValue(untouched)), $"{part.Name} was edited");
        }
    }

    [Fact]
    public async Task A_bots_own_voice_must_be_a_model_marked_for_it_and_both_slots_empty_return_it_to_the_spaces()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var connection = bot.ModelConnectionId;
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, connection, "reader", new ModelCapabilities { TextToSpeech = true });
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";

        var unmarked = await client.Put(route, Nothing() with { Voice = new BotVoiceBody(null, new VoiceChoiceBody(connection, "reader")) });
        var elsewhere = await client.Put(route, Nothing() with { Voice = new BotVoiceBody(new VoiceChoiceBody(Guid.CreateVersion7(), "reader"), null) });
        var saved = await PutFor<BotDetail>(client, route, Nothing() with { Voice = new BotVoiceBody(new VoiceChoiceBody(connection, "reader", "nova"), null) });
        await InSpace(alice.SpaceId, alice.UserId, async services =>
            (await services.GetRequiredService<DroverDbContext>().ModelCatalog.SingleAsync(entry => entry.Model == "reader", Token)).Capabilities = new ModelCapabilities());
        var kept = await PutFor<BotDetail>(client, route, Nothing() with { Name = "Renamed" });
        var cleared = await PutFor<BotDetail>(client, route, Nothing() with { Voice = new BotVoiceBody(null, null) });

        unmarked.StatusCode.Should().Be(HttpStatusCode.BadRequest, "reader is not marked as holding live calls");
        (await unmarked.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Contain("holding live calls");
        elsewhere.StatusCode.Should().Be(HttpStatusCode.BadRequest, "the connection is not this space's");
        saved.Voice.Should().BeEquivalentTo(new BotVoiceBody(new VoiceChoiceBody(connection, "reader", "nova"), null));
        kept.Voice.Should().BeEquivalentTo(saved.Voice, "an update that leaves the voice out keeps it, even when its model was unmarked since");
        cleared.Voice.Should().BeNull("a bot with neither slot chosen speaks as its space does");
    }

    [Fact]
    public async Task A_part_left_out_of_an_update_keeps_its_value()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<BotDetail>(client, route, Nothing() with { AcceptsBotRequests = false });
        var saved = await PutFor<BotDetail>(
            client,
            route,
            new UpdateBotRequest("Renamed", null, null, null, null, null, null, null, null, null, null, null, null));

        saved.AcceptsBotRequests.Should().BeFalse();
        saved.Should().Match<BotDetail>(found => found.Name == "Renamed" && found.Handle == bot.Handle && found.Instructions == bot.Instructions && found.Model == bot.Model);
    }

    [Fact]
    public async Task A_handle_the_name_made_follows_a_rename_and_the_server_keeps_it_unique()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var first = await CreateBot(client, alice.SpaceId, "New bot");
        var second = await CreateBot(client, alice.SpaceId, "New bot");
        var handSet = await CreateBot(client, alice.SpaceId, "Scout");
        var route = (BotSummary bot) => $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        UpdateBotRequest Rename(string name, string handle, bool follows) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: follows);

        first.Handle.Should().Be("new-bot");
        second.Handle.Should().Be("new-bot-2", "the server adds a number to keep a handle unique");

        // The second "New bot" is renamed to "Writer": its numbered handle follows.
        var writer = await PutFor<BotDetail>(client, route(second), Rename("Writer", BotHandles.Stem("Writer"), follows: true));
        writer.Handle.Should().Be("writer");

        // Another bot is renamed to a name whose handle is taken: the handle follows and the server numbers it.
        var other = await PutFor<BotDetail>(client, route(first), Rename("Writer", BotHandles.Stem("Writer"), follows: true));
        other.Handle.Should().Be("writer-2");

        // A handle a person chose stays when the name changes, and a taken one is refused, not renumbered, even when it
        // is exactly the handle the new name makes.
        await PutFor<BotDetail>(client, route(handSet), Rename("Scout", "my-scout", follows: false));
        var renamed = await PutFor<BotDetail>(client, route(handSet), Rename("Scout the second", null!, follows: false));
        renamed.Handle.Should().Be("my-scout");
        var takenByChoice = await client.Put(route(handSet), Rename("Writer", "writer", follows: false));
        takenByChoice.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a handle a person chose is refused when it is taken, not renumbered");
        (await GetFor<BotDetail>(client, route(handSet))).Handle.Should().Be("my-scout");
    }

    [Fact]
    public async Task A_handle_a_person_set_is_stored_as_chosen_and_stays_chosen_in_a_later_session_through_a_rename()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        await CreateBot(client, alice.SpaceId, "New bot");
        var second = await CreateBot(client, alice.SpaceId, "New bot");
        var route = $"{Space(alice.SpaceId)}/bots/{second.Id}/definition";
        UpdateBotRequest Edit(string? name, string? handle, bool? follows) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: follows);
        second.Handle.Should().Be("new-bot-2", "the server numbered it");
        (await GetFor<BotDetail>(client, route)).HandleChosen.Should().BeFalse("the name made it");

        // The person sets new-bot-2 themselves. It is the very handle the server made, spelled the same.
        var chosen = await PutFor<BotDetail>(client, route, Edit(null, "new-bot-2", follows: false));

        chosen.HandleChosen.Should().BeTrue();
        (await GetFor<BotDetail>(client, route)).HandleChosen.Should().BeTrue("it is stored, so a fresh editor session reads it");

        // A client that renames and still says the handle follows the name cannot undo the choice.
        var renamed = await PutFor<BotDetail>(client, route, Edit("Writer", "new-bot-2", follows: true));

        renamed.Handle.Should().Be("new-bot-2");
        renamed.HandleChosen.Should().BeTrue("a choice is never undone by an update");
    }

    [Fact]
    public async Task A_create_sent_again_with_the_same_request_id_returns_the_bot_it_made_even_when_the_request_was_edited()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var connection = await CreateConnection(client, alice.SpaceId, "For the draft");
        var requestId = Guid.CreateVersion7();
        var path = $"{Space(alice.SpaceId)}/bots";

        // The answer to the first request is lost, so the person sends it again with the draft edited in between.
        var first = await PostFor<BotSummary>(client, path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: requestId), HttpStatusCode.Created);
        var replay = await PostFor<BotSummary>(client, path, new CreateBotRequest("Writer the second", "Write at length.", connection.Id, null, RequestId: requestId), HttpStatusCode.Created);

        first.Id.Should().NotBe(requestId, "the server gives the bot its own id, never the one the client sent");
        replay.Id.Should().Be(first.Id);
        replay.Name.Should().Be("Writer", "the replay returns the bot as it was made and changes nothing");
        (await GetFor<List<BotSummary>>(client, path)).Should().ContainSingle(bot => bot.Id == first.Id);
        var entries = await InSpace(alice.SpaceId, alice.UserId, services => services.GetRequiredService<AuditRepository>().ListEntriesAbout(first.Id, Token));
        entries.Where(entry => entry.Action == "bot.created").Should().ContainSingle("a replay is not a second creation");
    }

    [Fact]
    public async Task Two_requests_with_the_same_request_id_sent_at_once_make_one_bot()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var connection = await CreateConnection(client, alice.SpaceId, "For the draft");
        var requestId = Guid.CreateVersion7();
        var path = $"{Space(alice.SpaceId)}/bots";

        var answers = await Task.WhenAll(
            Enumerable.Range(0, 4).Select(_ => client.Post(path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: requestId))));

        answers.Should().OnlyContain(answer => answer.StatusCode == HttpStatusCode.Created);
        (await GetFor<List<BotSummary>>(client, path)).Where(bot => bot.Name == "Writer").Should().ContainSingle();
    }

    [Fact]
    public async Task Two_admins_who_make_bots_of_the_same_name_never_take_each_others()
    {
        var alice = await SeedPerson("alice");
        var other = await SeedMember(alice.SpaceId, "other-admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice);
        var asOther = await SignIn(other.Email, other.Password);
        var connection = await CreateConnection(asAlice, alice.SpaceId, "Shared");
        var path = $"{Space(alice.SpaceId)}/bots";
        var alicesRequest = Guid.CreateVersion7();

        var alices = await PostFor<BotSummary>(asAlice, path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: alicesRequest), HttpStatusCode.Created);
        // The other admin sends alice's request id with the same words: the retry identity is kept with the maker, so it
        // is their own request, and it makes their own bot instead of returning, adopting or overwriting alice's.
        var others = await PostFor<BotSummary>(asOther, path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: alicesRequest), HttpStatusCode.Created);
        var othersAgain = await PostFor<BotSummary>(asOther, path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: alicesRequest), HttpStatusCode.Created);

        others.Id.Should().NotBe(alices.Id);
        othersAgain.Id.Should().Be(others.Id, "their own repeat finds their own bot");
        (await GetFor<List<BotSummary>>(asAlice, path)).Select(bot => bot.Id).Should().BeEquivalentTo([alices.Id, others.Id]);
    }

    [Fact]
    public async Task A_request_id_used_in_another_space_makes_no_difference_to_a_create_and_shows_nothing_of_that_space()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedPerson("bob");
        var asAlice = await SignIn(alice);
        var asBob = await SignIn(bob);
        var alicesConnection = await CreateConnection(asAlice, alice.SpaceId, "Alice's");
        var bobsConnection = await CreateConnection(asBob, bob.SpaceId, "Bob's");
        var alicesPath = $"{Space(alice.SpaceId)}/bots";
        var bobsPath = $"{Space(bob.SpaceId)}/bots";
        var shared = Guid.CreateVersion7();
        var fresh = Guid.CreateVersion7();

        var alices = await PostFor<BotSummary>(asAlice, alicesPath, new CreateBotRequest("Writer", "Alice writes.", alicesConnection.Id, null, RequestId: shared), HttpStatusCode.Created);
        // The same request id in another space, an id nobody used, and the id of alice's bot itself: each makes a bot and
        // is answered the same way, so nothing tells bob that alice's space holds any of them.
        var sameRequest = await PostFor<BotSummary>(asBob, bobsPath, new CreateBotRequest("Writer", "Bob writes.", bobsConnection.Id, null, RequestId: shared), HttpStatusCode.Created);
        var unused = await PostFor<BotSummary>(asBob, bobsPath, new CreateBotRequest("Editor", "Bob edits.", bobsConnection.Id, null, RequestId: fresh), HttpStatusCode.Created);
        var aliceBotId = await PostFor<BotSummary>(asBob, bobsPath, new CreateBotRequest("Reader", "Bob reads.", bobsConnection.Id, null, RequestId: alices.Id), HttpStatusCode.Created);

        Guid[] bobsIds = [sameRequest.Id, unused.Id, aliceBotId.Id];
        bobsIds.Should().OnlyHaveUniqueItems().And.NotContain(alices.Id);
        sameRequest.Instructions.Should().Be("Bob writes.", "bob's bot is his own, not alice's returned");
        (await GetFor<List<BotSummary>>(asBob, bobsPath)).Select(bot => bot.Id).Should().BeEquivalentTo(bobsIds);
        (await GetFor<List<BotSummary>>(asAlice, alicesPath)).Should().ContainSingle(bot => bot.Id == alices.Id, "bob's creates changed nothing in alice's space");

        // Each space still finds its own bot on a repeat.
        var bobsRepeat = await PostFor<BotSummary>(asBob, bobsPath, new CreateBotRequest("Writer", "Bob writes.", bobsConnection.Id, null, RequestId: shared), HttpStatusCode.Created);
        var alicesRepeat = await PostFor<BotSummary>(asAlice, alicesPath, new CreateBotRequest("Writer", "Alice writes.", alicesConnection.Id, null, RequestId: shared), HttpStatusCode.Created);
        bobsRepeat.Id.Should().Be(sameRequest.Id);
        alicesRepeat.Id.Should().Be(alices.Id);
    }

    [Fact]
    public async Task An_empty_request_id_and_the_request_id_of_a_removed_bot_are_refused_and_a_create_without_one_works_as_before()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var connection = await CreateConnection(client, alice.SpaceId, "For the draft");
        var path = $"{Space(alice.SpaceId)}/bots";
        var requestId = Guid.CreateVersion7();
        var made = await PostFor<BotSummary>(client, path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: requestId), HttpStatusCode.Created);
        (await client.Delete($"{path}/{made.Id}")).EnsureSuccessStatusCode();

        var empty = await client.Post(path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: Guid.Empty));
        var removed = await client.Post(path, new CreateBotRequest("Writer", "Write briefly.", connection.Id, null, RequestId: requestId));
        var one = await PostFor<BotSummary>(client, path, new CreateBotRequest("Twin", "Write briefly.", connection.Id, null), HttpStatusCode.Created);
        var two = await PostFor<BotSummary>(client, path, new CreateBotRequest("Twin", "Write briefly.", connection.Id, null), HttpStatusCode.Created);

        empty.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        removed.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a removed bot is not brought back by a replay");
        two.Id.Should().NotBe(one.Id, "without a request id there is no replay: each request makes a bot, as before");
        two.Handle.Should().Be("twin-2");
    }

    [Fact]
    public async Task Two_successive_renames_that_say_the_handle_follows_the_name_number_a_collision_and_keep_following()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var taken = await CreateBot(client, alice.SpaceId, "Writer");
        var bot = await CreateBot(client, alice.SpaceId, "Scout");
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        // The request an editor builds from a draft whose handle follows the name: the name's handle, and the intent.
        UpdateBotRequest Rename(string name) =>
            new(name, BotHandles.Stem(name), null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: true);

        // The first rename collides with another bot's handle: the server numbers it instead of refusing.
        var first = await PutFor<BotDetail>(client, route, Rename("Writer"));
        // A second rename, saved after the first, still follows: the first save did not record a choice.
        var second = await PutFor<BotDetail>(client, route, Rename("Author"));

        taken.Handle.Should().Be("writer");
        first.Handle.Should().Be("writer-2");
        first.HandleChosen.Should().BeFalse("a handle the name made is not recorded as chosen, even when it was numbered");
        second.Handle.Should().Be("author");
        second.HandleChosen.Should().BeFalse();
    }

    [Fact]
    public async Task A_client_that_does_not_say_whether_the_handle_follows_records_it_as_chosen_so_a_rename_through_it_stops_following()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId, "Scout");
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        UpdateBotRequest WithoutIntent(string name, string handle) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null);

        var renamed = await PutFor<BotDetail>(client, route, WithoutIntent("Writer", "writer"));

        renamed.HandleChosen.Should().BeTrue("this is why every editor builds its request from BotDraft, which says what it means");
    }

    [Fact]
    public async Task A_handle_that_was_chosen_is_not_renumbered_by_a_client_that_says_it_follows_the_name()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var other = await CreateBot(client, alice.SpaceId, "Writer");
        var bot = await CreateBot(client, alice.SpaceId, "Scout");
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        UpdateBotRequest Edit(string? name, string? handle, bool? follows) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: follows);
        await PutFor<BotDetail>(client, route, Edit(null, "scout", follows: false));

        var refused = await client.Put(route, Edit("Writer", BotHandles.Stem("Writer"), follows: true));

        other.Handle.Should().Be("writer");
        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a chosen handle is never renumbered, so the taken one is refused");
        (await GetFor<BotDetail>(client, route)).Handle.Should().Be("scout");
    }

    [Fact]
    public async Task A_request_that_does_not_say_records_a_changed_handle_as_chosen_and_keeps_an_unchanged_one()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId, "Scout");
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        UpdateBotRequest Edit(string? name, string? handle) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null);

        var untouched = await PutFor<BotDetail>(client, route, Edit("Scout the first", null));
        var changed = await PutFor<BotDetail>(client, route, Edit(null, "my-scout"));
        var later = await PutFor<BotDetail>(client, route, Edit("Scout again", null));

        untouched.HandleChosen.Should().BeFalse("no handle was sent");
        changed.HandleChosen.Should().BeTrue("a client that does not say and changes the handle has chosen it");
        later.HandleChosen.Should().BeTrue();
        later.Handle.Should().Be("my-scout");
    }

    [Fact]
    public async Task A_handle_an_earlier_server_made_with_every_separator_kept_follows_a_rename()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId, "A  B");
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        bot.Handle.Should().Be("a-b", "separators now make one hyphen");
        UpdateBotRequest Edit(string name, string handle, bool follows) =>
            new(name, handle, null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: follows);

        // A bot from before the server stored whether the handle was chosen: its handle has every separator kept and
        // its flag is false, so only the spelling says the name made it.
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            await db.Bots.Where(found => found.Id == bot.Id)
                .ExecuteUpdateAsync(set => set.SetProperty(found => found.Handle, "a--b").SetProperty(found => found.HandleChosen, false), Token);
            return 0;
        });

        var renamed = await PutFor<BotDetail>(client, route, Edit("Writer", BotHandles.Stem("Writer"), follows: true));

        renamed.Handle.Should().Be("writer", "the handle an earlier server made from the name follows it");
    }

    [Fact]
    public async Task A_name_longer_than_a_handle_may_be_still_makes_a_handle_the_server_accepts()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var first = await CreateBot(client, alice.SpaceId, "First");
        var longName = new string('a', 150);
        var route = $"{Space(alice.SpaceId)}/bots/{first.Id}/definition";
        await CreateBot(client, alice.SpaceId, longName);

        var renamed = await PutFor<BotDetail>(
            client,
            route,
            new UpdateBotRequest(longName, BotHandles.Stem(longName), null, null, null, null, null, null, null, null, null, null, null, HandleFollowsName: true));

        renamed.Handle.Length.Should().BeLessThanOrEqualTo(BotHandles.MaxLength);
        renamed.Handle.Should().StartWith(BotHandles.Stem(longName)).And.EndWith("-2", "the stem is taken by the bot made with that name");
    }

    [Fact]
    public async Task A_new_bot_summarizes_and_an_older_screen_may_still_save_a_word_that_used_to_be_valid()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        var fresh = await GetFor<BotDetail>(client, route);
        fresh.MemorySettings.Compaction.Should().Be("summarization");
        fresh.MemorySettings.CompactAtPercent.Should().BeNull("the server's default applies until a person chooses");

        foreach (var (sent, kept) in new[] { ("none", "summarization"), ("tool_results", "summarization"), ("truncation", "sliding_window") })
        {
            var saved = await PutFor<BotDetail>(
                client,
                route,
                new UpdateBotRequest(null, null, null, null, null, null, null, null, new MemorySettingsBody(true, sent, 20_000, 3), null, null, null, null, null));

            saved.MemorySettings.Compaction.Should().Be(kept, $"{sent} is read as the nearest strategy left");
            saved.MemorySettings.CompactAtTokens.Should().Be(20_000, "the rest of the setting is kept");
            saved.MemorySettings.KeepRecentMessages.Should().Be(3);
        }
    }

    [Theory]
    [MemberData(nameof(RefusedEdits))]
    public async Task An_edit_that_does_not_hold_is_refused_in_words_and_nothing_changes(string what, UpdateBotRequest edit, string expected)
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await CreateBot(client, alice.SpaceId, "Taken");
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, bot.ModelConnectionId, "plain", new ModelCapabilities { MaxOutputTokens = 500 });

        var refused = await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/definition", edit);
        var problem = await refused.Content.ReadFromJsonAsync<JsonElement>(Token);
        var after = await GetFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
        problem.GetProperty("title").GetString().Should().Contain(expected, what);
        after.Should().Match<BotDetail>(found => found.Name == "Helper" && found.Handle == "helper" && found.Model == "scripted", "a refused edit stores nothing");
    }

    public static TheoryData<string, UpdateBotRequest, string> RefusedEdits()
    {
        var nothing = new UpdateBotRequest(null, null, null, null, null, null, null, null, null, null, null, null, null);
        return new()
        {
            { "blank name", nothing with { Name = " " }, "Give the bot a name" },
            { "handle with a space", nothing with { Handle = "not a handle" }, "A handle is" },
            { "handle in use", nothing with { Handle = "taken" }, "already uses the handle taken" },
            { "unknown connection", nothing with { ModelConnectionId = Guid.CreateVersion7() }, "model connection of this space" },
            { "unknown avatar file", nothing with { Avatar = new BotAvatarBody(null, Guid.CreateVersion7()) }, "not a file of this space" },
            { "temperature out of range", nothing with { ModelSettings = new ModelSettingsBody(3, null, null, "off", false) }, "Temperature is between" },
            { "misspelled web search", nothing with { ModelSettings = new ModelSettingsBody(null, null, null, "sometimes", false) }, "Web search is" },
            { "answer longer than the model writes", nothing with { Name = "Kept", Model = "plain", ModelSettings = new ModelSettingsBody(null, 501, null, "off", false) }, "at most 500 tokens" },
            { "effort on a model without one", nothing with { Model = "plain", ModelSettings = new ModelSettingsBody(null, null, "high", "off", false) }, "no reasoning effort" },
            { "web search on a model without it", nothing with { Model = "plain", ModelSettings = new ModelSettingsBody(null, null, null, "on", false) }, "no built-in web search" },
            { "structured output on a model without it", nothing with { Model = "plain", ModelSettings = new ModelSettingsBody(null, null, null, "off", true) }, "structured output" },
            { "misspelled compaction", nothing with { MemorySettings = new MemorySettingsBody(true, "squash", null, null) }, "how long threads are kept short" },
            { "negative threshold", nothing with { MemorySettings = new MemorySettingsBody(true, "sliding_window", -1, null) }, "above zero" },
            { "no share of the context", nothing with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null, null, null, 0) }, "from 1 to 100 percent" },
            { "more than all of the context", nothing with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null, null, null, 101) }, "from 1 to 100 percent" },
            { "misspelled sandbox", nothing with { SandboxPolicy = "public" }, "A sandbox is" },
            { "host with a scheme", nothing with { SandboxSettings = new SandboxSettingsBody("allowlist", ["https://example.com"], null) }, "is not a host name" },
            { "shared with a stranger", nothing with { SandboxPolicy = "named", SandboxSharedWith = [Guid.CreateVersion7()] }, "only with bots of this space" },
            { "no model calls at all", nothing with { RunLimits = new RunLimitsBody(0, null, null) }, "The limit on model calls is a whole number of 1 or more" },
            { "no tokens at all", nothing with { RunLimits = new RunLimitsBody(null, 0, null) }, "The limit on tokens is a whole number of 1 or more" },
            { "fewer handoffs than none", nothing with { RunLimits = new RunLimitsBody(null, null, -1) }, "The limit on handoffs is a whole number of 0 or more" },
            { "negative build limit", nothing with { BuildLimits = new BuildLimitsBody(-1, null) }, "build limit" },
            { "endless reasoning effort on a model nobody knows", nothing with { ModelSettings = new ModelSettingsBody(null, null, new string('x', 2_000_000), "off", false) }, "reasoning effort" },
            { "an answer longer than any model writes", nothing with { ModelSettings = new ModelSettingsBody(null, int.MaxValue, null, "off", false) }, "longest answer" },
            { "a threshold larger than any context", nothing with { MemorySettings = new MemorySettingsBody(true, "sliding_window", int.MaxValue, null) }, "at most" },
            { "more kept messages than a thread holds", nothing with { MemorySettings = new MemorySettingsBody(true, "sliding_window", null, int.MaxValue) }, "at most" },
            { "a note longer than the server allows", nothing with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null, DeploymentPolicy.SelfHostedMaxMemoryNoteCharacters + 1) }, "A note may hold at most 1000 characters on this server" },
            { "an empty allowance for one note", nothing with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null, 0) }, "A note may hold at most" },
            { "more notes than the server allows", nothing with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null, null, DeploymentPolicy.SelfHostedMaxMemoryCharactersPerPerson + 1) }, "notes about one person may hold at most 20000 characters" },
            { "a host that is nothing", nothing with { SandboxSettings = new SandboxSettingsBody("allowlist", [null!], null) }, "is not a host name" },
            { "a blank host", nothing with { SandboxSettings = new SandboxSettingsBody("allowlist", [" "], null) }, "is not a host name" },
        };
    }

    [Fact]
    public async Task The_editor_is_told_what_the_space_lets_one_run_use()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var options = await GetFor<BotRunLimitOptions>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/limits/options");

        options.Should().Be(new BotRunLimitOptions(null, DeploymentPolicy.SelfHostedMaxTokensPerRun, DeploymentPolicy.SelfHostedMaxRunsPerDelegationTree));
    }

    [Fact]
    public async Task A_bot_limit_above_a_configured_space_ceiling_is_refused()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var route = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var space = await db.Spaces.SingleAsync(found => found.Id == alice.SpaceId, Token);
            space.Settings = new SpaceSettings { MaxStepsPerRun = 100 };
            await db.SaveChangesAsync(Token);
            return 0;
        });
        var before = await GetFor<BotDetail>(client, route);

        var refused = await client.Put(route, Nothing() with { RunLimits = new RunLimitsBody(500, null, null) });
        var after = await GetFor<BotDetail>(client, route);

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a bot limit above the space's configured ceiling is refused");
        (await Title(refused)).Should().Contain("from 1 to 100, the most this space allows");
        after.RunLimits.Should().Be(before.RunLimits, "a refused edit stores nothing");
    }

    [Fact]
    public async Task A_screen_reader_must_be_a_model_of_this_space_that_the_catalog_says_reads_images()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedPerson("bob");
        var asAlice = await SignIn(alice);
        var asBob = await SignIn(bob);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var own = await CreateConnection(asAlice, alice.SpaceId, "Eyes");
        var theirs = await CreateConnection(asBob, bob.SpaceId, "Bob's eyes");
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, own.Id, "seeing", new ModelCapabilities { Vision = true });
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, own.Id, "blind", new ModelCapabilities());
        await SeedCatalogEntry(bob.SpaceId, bob.UserId, theirs.Id, "seeing", new ModelCapabilities { Vision = true });
        var at = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";

        List<(string What, ScreenReaderBody Reader, string Expected)> refused =
        [
            ("another space's connection", new ScreenReaderBody(theirs.Id, "seeing"), "not on a model connection of this space"),
            ("a connection that is not there", new ScreenReaderBody(Guid.CreateVersion7(), "seeing"), "not on a model connection of this space"),
            ("a model that cannot read images", new ScreenReaderBody(own.Id, "blind"), "Plain cannot read images"),
            ("a model the catalog does not list", new ScreenReaderBody(own.Id, "unlisted"), "does not know whether unlisted can read images"),
            ("no model at all", new ScreenReaderBody(own.Id, " "), "Choose a model to read the screen"),
        ];

        foreach (var (what, reader, expected) in refused)
        {
            var response = await asAlice.Put(at, Nothing() with { SandboxSettings = new SandboxSettingsBody("off", [], null, true, reader) });
            response.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
            (await Title(response)).Should().Contain(expected, what);
        }

        (await GetFor<BotDetail>(asAlice, at)).SandboxSettings.ScreenReader.Should().BeNull("a refused reader is not stored");

        var chosen = await PutFor<BotDetail>(asAlice, at, Nothing() with { SandboxSettings = new SandboxSettingsBody("off", [], null, true, new ScreenReaderBody(own.Id, "seeing")) });
        chosen.SandboxSettings.ScreenReader.Should().Be(new ScreenReaderBody(own.Id, "seeing"));
        (await GetFor<BotDetail>(asAlice, at)).SandboxSettings.ScreenReader.Should().Be(new ScreenReaderBody(own.Id, "seeing"));

        var cleared = await PutFor<BotDetail>(asAlice, at, Nothing() with { SandboxSettings = new SandboxSettingsBody("off", [], null, true) });
        cleared.SandboxSettings.ScreenReader.Should().BeNull("the bot's own model reads the screen again");
    }

    [Fact]
    public async Task The_sandbox_options_follow_the_provider_as_well_as_the_rules()
    {
        sandboxes = new MemorySandboxProvider
        {
            Capabilities = MemorySandboxProvider.Everything with
            {
                Desktop = false,
                Networks = new HashSet<NetworkAccess> { NetworkAccess.Off },
                PauseKeepsProcesses = false,
            },
        };
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var response = await client.Get($"{Space(alice.SpaceId)}/bots/{bot.Id}/sandbox/options");
        var body = await response.Content.ReadAsStringAsync(Token);
        var options = JsonSerializer.Deserialize<BotSandboxOptions>(body, JsonSerializerOptions.Web)!;

        response.StatusCode.Should().Be(HttpStatusCode.OK);
        options.Available.Should().BeTrue();
        options.Desktop.Should().BeFalse("the server's rules allow a screen, and the provider has none");
        options.OpenNetwork.Should().BeFalse("the server's rules allow the open internet, and the provider cannot give it");
        options.Networks.Should().Equal("off");
        options.PauseKeepsProcesses.Should().BeFalse();
        body.Should().NotContain($"\"{sandboxes.Kind}\"", "no answer names the provider");
    }

    [Fact]
    public async Task The_sandbox_options_list_every_network_a_provider_with_all_of_them_offers_in_order()
    {
        sandboxes = new MemorySandboxProvider();
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var options = await GetFor<BotSandboxOptions>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/sandbox/options");

        options.Should().Match<BotSandboxOptions>(found => found.Desktop && found.OpenNetwork && found.PauseKeepsProcesses);
        options.Networks.Should().Equal("off", "allowlist", "open");
    }

    [Fact]
    public async Task The_sandbox_options_list_the_sizes_the_provider_can_make()
    {
        sandboxes = new MemorySandboxProvider();
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var options = await GetFor<BotSandboxOptions>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/sandbox/options");

        options.Sizes!.Select(size => size.Name).Should().Equal("small", "standard", "large");
        options.Sizes!.Select(size => size.Label).Should().Equal("Small (1 core, 1 GB)", "Standard (2 cores, 2 GB)", "Large (4 cores, 8 GB)");
        options.CustomSize.Should().BeTrue();
        options.MaxCpu.Should().BeNull("a self-hosted server has no ceiling");
        options.MaxMemoryMb.Should().BeNull();
    }

    [Fact]
    public async Task A_provider_that_sets_neither_offers_no_sizes()
    {
        sandboxes = new MemorySandboxProvider
        {
            Capabilities = MemorySandboxProvider.Everything with { CpuAtCreate = false, MemoryAtCreate = false },
        };
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);

        var options = await GetFor<BotSandboxOptions>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/sandbox/options");

        options.Sizes.Should().BeNullOrEmpty();
        options.CustomSize.Should().BeFalse();
    }

    [Fact]
    public async Task A_size_that_is_not_offered_is_refused_and_a_size_change_keeps_the_sandbox_settings()
    {
        sandboxes = new MemorySandboxProvider();
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var at = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";

        var refused = await client.Put(at, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null, Size: "huge") });
        var cores = await client.Put(at, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null, Cpu: 2) });
        var saved = await PutFor<BotDetail>(client, at, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null, Size: "large") });

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Be("This server does not offer that sandbox size. Choose one from the list.");
        cores.StatusCode.Should().Be(HttpStatusCode.BadRequest, "cores need a custom size");
        saved.SandboxSettings.Size.Should().Be("large");
        (await GetFor<BotDetail>(client, at)).SandboxSettings.Size.Should().Be("large");
    }

    [Fact]
    public async Task Saving_a_setting_the_provider_cannot_do_is_refused_in_words()
    {
        sandboxes = new MemorySandboxProvider
        {
            Capabilities = MemorySandboxProvider.Everything with
            {
                Desktop = false,
                Networks = new HashSet<NetworkAccess> { NetworkAccess.Off },
            },
        };
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var at = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";

        List<(string What, SandboxSettingsBody Settings, string Expected)> refused =
        [
            ("a screen", new SandboxSettingsBody("off", [], null, Desktop: true),
                "This server's sandbox provider has no sandboxes with a screen. Turn Desktop off."),
            ("named hosts", new SandboxSettingsBody("allowlist", ["example.com"], null),
                "This server's sandbox provider cannot limit a sandbox to named hosts. Choose Off."),
            ("the open internet", new SandboxSettingsBody("open", [], null),
                "This server's sandbox provider cannot give a sandbox the open internet. Choose Off."),
        ];

        foreach (var (what, settings, expected) in refused)
        {
            var response = await client.Put(at, Nothing() with { SandboxPolicy = "private", SandboxSettings = settings });
            response.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
            (await Title(response)).Should().Be(expected, what);
        }

        var after = await GetFor<BotDetail>(client, at);
        after.SandboxSettings.Should().Match<SandboxSettingsBody>(found => found.Network == "off" && !found.Desktop, "a refused setting is not stored");
        var allowed = await PutFor<BotDetail>(client, at, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null) });
        allowed.SandboxPolicy.Should().Be("private", "what the provider can do is saved");
    }

    #endregion

    #region Lifecycle

    [Fact]
    public async Task Cloning_a_bot_with_initiative_off_keeps_it_off()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await PutFor<BotDetail>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition",
            Nothing() with { InitiativeAllowed = false });

        var copy = await PostFor<BotDetail>(
            client,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/duplicate",
            HttpStatusCode.Created);

        copy.InitiativeAllowed.Should().BeFalse();
    }

    [Fact]
    public async Task A_bot_is_duplicated_paused_resumed_and_removed_and_its_row_stays()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        await PutFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition", Nothing() with { DescriptionForBots = "Looks things up." });
        await client.Post($"{Space(alice.SpaceId)}/bots/{bot.Id}/schedules", new BotScheduleBody("0 9 * * *", "UTC", "Morning report", "new_thread", true));

        var copy = await PostFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/duplicate", HttpStatusCode.Created);
        var copyTools = await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{copy.Id}/tools");
        var copySchedules = await GetFor<List<BotScheduleResponse>>(client, $"{Space(alice.SpaceId)}/bots/{copy.Id}/schedules");
        var paused = await PostFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/pause", HttpStatusCode.OK);
        var resumed = await PostFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/resume", HttpStatusCode.OK);
        var removed = await client.Delete($"{Space(alice.SpaceId)}/bots/{bot.Id}");
        var gone = await client.Get($"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");
        var again = await client.Delete($"{Space(alice.SpaceId)}/bots/{bot.Id}");
        var listed = await GetFor<List<BotSummary>>(client, $"{Space(alice.SpaceId)}/bots");
        var stored = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<DroverDbContext>().Bots.AsNoTracking().SingleAsync(row => row.Id == bot.Id, Token));

        copy.Should().Match<BotDetail>(found => found.Name == "Helper copy" && found.Handle == "helper-copy" && found.DescriptionForBots == "Looks things up." && found.Status == "active" && found.ParentBotId == null);
        copyTools.Should().ContainSingle(tool => tool.Name == "time.now").Which.Grant.Should().Be("allow", "the copy can use what the source could");
        copySchedules.Should().BeEmpty("a schedule is not copied");
        paused.Status.Should().Be("paused");
        resumed.Status.Should().Be("active");
        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        gone.StatusCode.Should().Be(HttpStatusCode.NotFound);
        again.StatusCode.Should().Be(HttpStatusCode.NotFound);
        listed.Should().ContainSingle(found => found.Id == copy.Id);
        stored.Status.Should().Be(Contracts.Bots.BotStatus.Removed, "removing a bot keeps its row and its history");
    }

    [Fact]
    public async Task Removing_a_bot_ends_the_sandbox_shares_with_it_and_the_bots_that_shared_stay_saveable()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var keeper = await CreateBot(client, alice.SpaceId, "Keeper");
        var leaver = await CreateBot(client, alice.SpaceId, "Leaver");
        var definition = $"{Space(alice.SpaceId)}/bots/{keeper.Id}/definition";
        await PutFor<BotDetail>(client, definition, Nothing() with { SandboxPolicy = "named", SandboxSharedWith = [leaver.Id] });

        (await client.Delete($"{Space(alice.SpaceId)}/bots/{leaver.Id}")).EnsureSuccessStatusCode();
        var read = await GetFor<BotDetail>(client, definition);
        var renamed = await client.Put(definition, Nothing() with { Name = "Still here" });
        var whole = await client.Put(definition, new UpdateBotRequest(
            "Still here", read.Handle, read.Avatar, read.DescriptionForBots, read.Instructions, read.ModelConnectionId, read.Model,
            read.ModelSettings, read.MemorySettings, read.SandboxPolicy, read.SandboxSettings, read.SandboxSharedWith, read.BuildLimits));

        read.SandboxSharedWith.Should().BeEmpty("a removed bot shares nothing");
        renamed.StatusCode.Should().Be(HttpStatusCode.OK, await renamed.Content.ReadAsStringAsync(Token));
        whole.StatusCode.Should().Be(HttpStatusCode.OK, "the editor sends back what it read");
    }

    [Fact]
    public async Task A_bot_set_to_no_sandbox_answers_its_save_and_its_sandbox_is_retired_and_read_as_none()
    {
        sandboxes = new MemorySandboxProvider();
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var definition = $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition";
        var sandbox = $"{Space(alice.SpaceId)}/bots/{bot.Id}/sandbox";
        await PutFor<BotDetail>(client, definition, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null) });
        (await client.Post($"{sandbox}/commands", new SandboxCommandRequest("true"))).EnsureSuccessStatusCode();

        var saved = await client.Put(definition, Nothing() with { SandboxPolicy = "none" });
        var status = await GetFor<BotSandboxStatus>(client, sandbox);
        var live = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<SandboxRepository>().FindLiveForOwner(bot.Id, Token));

        saved.StatusCode.Should().Be(HttpStatusCode.OK, await saved.Content.ReadAsStringAsync(Token));
        status.Should().Match<BotSandboxStatus>(found => found.State == "none" && !found.HasSandbox);
        live.Should().BeNull("the sandbox it had is retired, for the sweep to pause and later destroy");
        (await Audit(alice, bot.Id)).Where(entry => entry.Action == "bot.updated" && entry.Data.TryGetProperty("retired_sandbox_owner_ids", out _))
            .Should().ContainSingle().Which.Data.GetProperty("retired_sandbox_owner_ids")[0].GetGuid().Should().Be(bot.Id);
    }

    #endregion

    #region Access

    [Fact]
    public async Task Only_editors_receive_the_saved_purpose_in_the_crew_list()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var owner = await SignIn(alice);
        var bot = await CreateBot(owner, alice.SpaceId);
        var path = $"{Space(alice.SpaceId)}/bots";
        var edit = Nothing() with { DescriptionForBots = "Sample team lead" };
        await PutFor<BotDetail>(owner, $"{path}/{bot.Id}/definition", edit);

        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asMember = await SignIn(member.Email, member.Password);
        (await GetFor<List<BotSummary>>(owner, path))
            .Single(row => row.Id == bot.Id).Purpose.Should().Be("Sample team lead");
        (await GetFor<List<BotSummary>>(asAdmin, path))
            .Single(row => row.Id == bot.Id).Purpose.Should().Be("Sample team lead");
        (await GetFor<List<BotSummary>>(asMember, path))
            .Single(row => row.Id == bot.Id).Purpose.Should().BeNull();
    }

    [Fact]
    public async Task Only_owners_and_admins_reach_the_editor_and_another_space_sees_nothing()
    {
        var alice = await SeedPerson("alice");
        var outsider = await SeedPerson("outsider");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asOwner = await SignIn(alice);
        var asMember = await SignIn(member.Email, member.Password);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asOutsider = await SignIn(outsider);
        var bot = await CreateBot(asOwner, alice.SpaceId);
        var tool = (await GetFor<List<BotToolEntry>>(asOwner, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        var schedule = await PostFor<BotScheduleResponse>(asOwner, $"{Space(alice.SpaceId)}/bots/{bot.Id}/schedules", new BotScheduleBody("0 9 * * *", "UTC", "Report", "new_thread", true), HttpStatusCode.Created);
        var root = $"{Space(alice.SpaceId)}/bots/{bot.Id}";
        var body = new BotScheduleBody("0 9 * * *", "UTC", "Report", "new_thread", true);

        List<(string What, Func<ApiClient, string, Task<HttpResponseMessage>> Call)> routes =
        [
            ("read the definition", (client, at) => client.Get($"{at}/definition")),
            ("change the definition", (client, at) => client.Put($"{at}/definition", Nothing() with { Name = "Taken over" })),
            ("list tools", (client, at) => client.Get($"{at}/tools")),
            ("set a grant", (client, at) => client.Put($"{at}/tools/{tool.ToolId}", new SetToolGrantRequest("ask"))),
            ("list schedules", (client, at) => client.Get($"{at}/schedules")),
            ("add a schedule", (client, at) => client.Post($"{at}/schedules", body)),
            ("change a schedule", (client, at) => client.Put($"{at}/schedules/{schedule.Id}", body)),
            ("remove a schedule", (client, at) => client.Delete($"{at}/schedules/{schedule.Id}")),
            ("duplicate", (client, at) => client.Post($"{at}/duplicate")),
            ("pause", (client, at) => client.Post($"{at}/pause")),
            ("resume", (client, at) => client.Post($"{at}/resume")),
            ("remove", (client, at) => client.Delete(at)),
        ];

        foreach (var (what, call) in routes)
        {
            var memberStatus = what is "list schedules" or "add a schedule" or "change a schedule"
                ? HttpStatusCode.NotFound
                : HttpStatusCode.Forbidden;
            (await call(asMember, root)).StatusCode.Should().Be(memberStatus, $"a member may not {what}");
            (await call(asOutsider, root)).StatusCode.Should().Be(HttpStatusCode.NotFound, $"a person outside the space may not {what}");
            (await call(asOutsider, $"{Space(outsider.SpaceId)}/bots/{bot.Id}")).StatusCode.Should().Be(HttpStatusCode.NotFound, $"a bot id from another space finds nothing to {what}");
        }

        var unsigned = await asOwner.PostWithoutToken($"{root}/pause");
        var after = await GetFor<BotDetail>(asAdmin, $"{root}/definition");
        var byAdmin = await asAdmin.Put($"{root}/definition", Nothing() with { Name = "Admin was here" });

        unsigned.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a state-changing request needs the antiforgery token");
        after.Should().Match<BotDetail>(found => found.Name == "Helper" && found.Status == "active", "no refused request changed the bot");
        byAdmin.StatusCode.Should().Be(HttpStatusCode.OK, "an admin edits bots");
    }

    #endregion

    #region Tools

    [Fact]
    public async Task A_new_space_already_holds_the_built_in_tools_as_rows()
    {
        var (_, session, _) = await SetUpFirstAccount();
        var spaceId = session.Spaces[0].Id;

        var tools = await InSpace(spaceId, session.UserId, services =>
            services.GetRequiredService<DroverDbContext>().Tools.AsNoTracking().ToListAsync(Token));

        tools.Should().ContainSingle(tool => tool.Name == "time.now" && tool.SourceKind == ToolSourceKind.Builtin);
    }

    [Fact]
    public async Task A_tool_set_to_off_is_not_in_the_request_the_runtime_sends_to_the_model()
    {
        script = new ScriptedModel([new TextOutput("First.")], [new TextOutput("Second.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var tool = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        await Ask(client, alice.SpaceId, bot.Id, "With the tool");

        var off = await PutFor<BotToolEntry>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("off"));
        var listed = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        await Ask(client, alice.SpaceId, bot.Id, "Without the tool");
        var misspelled = await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("maybe"));
        var unknown = await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/tools/{Guid.CreateVersion7()}", new SetToolGrantRequest("allow"));

        tool.Should().Match<BotToolEntry>(found => found.Name == "time.now" && found.Title == "Current time" && found.Source == "builtin" && found.Grant == "allow" && found.Ceiling == "allow" && found.Sensitivity == "read");
        off.Grant.Should().Be("off");
        listed.Grant.Should().Be("off");
        var automationTools = AutomationTools.AllowedByDefault.Concat(AutomationTools.AskedByDefault)
            .Select(BuiltinTool.ModelName);
        model!.ToolsOffered[0].Should().BeEquivalentTo(
            ["time_now", "conversation_show", "conversation_reply_to", "crew_list", "crew_add", "crew_change", "crew_remove",
                "plan_read", "plan_update", "conversation_read", "conversation_search", LookupTools.ReadResultName, .. automationTools],
            "the granted tools are sent to the model");
        model.ToolsOffered[1].Should().BeEquivalentTo(
            ["conversation_show", "conversation_reply_to", "crew_list", "crew_add", "crew_change", "crew_remove",
                "plan_read", "plan_update", "conversation_read", "conversation_search", LookupTools.ReadResultName, .. automationTools],
            "a tool with no grant is never sent to the model");
        misspelled.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task A_grant_changed_during_a_run_takes_effect_on_its_next_tool_call()
    {
        script = new ScriptedModel([new ToolCallOutput("c1", "time_now")], [new TextOutput("I may not.")]);
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var tool = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        _ = Services;

        // The run has assembled its tools and is at the model when a person turns the tool off in the editor.
        model!.BeforeCall = async call =>
        {
            if (call == 0)
            {
                (await client.Put($"{Space(alice.SpaceId)}/bots/{bot.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("off"))).EnsureSuccessStatusCode();
            }
        };

        var thread = await Ask(client, alice.SpaceId, bot.Id, "What time is it?");
        var parts = (await GetFor<List<MessageResponse>>(client, $"{Space(alice.SpaceId)}/threads/{thread}/messages")).SelectMany(message => message.Parts).ToList();

        model.ToolsOffered[0].Should().Contain("time_now", "the tool was granted when the run started");
        parts.Should().ContainSingle(part => part.Kind == "tool_result").Which.Result.Should().Contain("no grant", "the gate reads the grant again when the call is made");
    }

    [Fact]
    public async Task A_child_is_never_given_more_than_its_parent_holds()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var atlas = await CreateBot(client, alice.SpaceId, "Atlas");
        var child = await SeedChild(alice.SpaceId, alice.UserId, atlas.Id, "Scout");
        var tool = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{atlas.Id}/tools")).Single(entry => entry.Name == "time.now");
        var grant = $"{Space(alice.SpaceId)}/bots/{child}/tools/{tool.ToolId}";

        var asParentHolds = await client.Put(grant, new SetToolGrantRequest("allow"));
        await PutFor<BotToolEntry>(client, $"{Space(alice.SpaceId)}/bots/{atlas.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("ask"));
        var listed = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{child}/tools")).Single(entry => entry.Name == "time.now");
        var aboveAsk = await client.Put(grant, new SetToolGrantRequest("allow"));
        var atAsk = await client.Put(grant, new SetToolGrantRequest("ask"));
        await PutFor<BotToolEntry>(client, $"{Space(alice.SpaceId)}/bots/{atlas.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("off"));
        var withoutParent = await client.Put(grant, new SetToolGrantRequest("ask"));
        var turnedOff = await client.Put(grant, new SetToolGrantRequest("off"));

        asParentHolds.StatusCode.Should().Be(HttpStatusCode.OK);
        listed.Should().Match<BotToolEntry>(found => found.Grant == "allow" && found.Ceiling == "ask" && found.CeilingBotName == "Atlas");
        aboveAsk.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Title(aboveAsk)).Should().Be("Atlas has this tool set to ask. Raise it on Atlas first.");
        atAsk.StatusCode.Should().Be(HttpStatusCode.OK);
        withoutParent.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Title(withoutParent)).Should().Be("Atlas does not have this tool. Give it to Atlas first.");
        turnedOff.StatusCode.Should().Be(HttpStatusCode.OK, "a grant can always be lowered");
    }

    [Fact]
    public async Task A_child_is_never_set_to_ask_less_than_a_bot_above_it()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var atlas = await CreateBot(client, alice.SpaceId, "Atlas");
        var child = await SeedChild(alice.SpaceId, alice.UserId, atlas.Id, "Scout");
        var level = new UpdateBotRequest(null, null, null, null, null, null, null, null, null, null, null, null, null);
        await PutFor<SpaceApprovalsResponse>(client, $"{Space(alice.SpaceId)}/approvals", new SetSpaceApprovalsRequest("never", false));
        await PutFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{atlas.Id}/definition", level with { ApprovalLevel = "risky" });

        var looser = await client.Put($"{Space(alice.SpaceId)}/bots/{child}/definition", level with { ApprovalLevel = "never" });
        var same = await PutFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{child}/definition", level with { ApprovalLevel = "risky" });
        var stricter = await PutFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{child}/definition", level with { ApprovalLevel = "writes" });

        looser.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(looser)).Should().Be(ApprovalLevelService.LooserThanBotAbove(ApprovalLevel.AskBeforeRisky));
        same.ApprovalLevel.Should().Be("risky");
        stricter.ApprovalLevel.Should().Be("writes");
    }

    [Fact]
    public async Task An_admin_sets_connected_tools_on_a_child_without_granting_its_parent()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var atlas = await CreateBot(client, alice.SpaceId, "Atlas");
        var child = await SeedChild(alice.SpaceId, alice.UserId, atlas.Id, "Ledger");
        var sibling = await SeedChild(alice.SpaceId, alice.UserId, atlas.Id, "Scout");
        var grandchild = await SeedChild(alice.SpaceId, alice.UserId, child, "Clerk");
        var childTools = $"{Space(alice.SpaceId)}/bots/{child}/tools";
        var ids = await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var connection = new ToolConnection
            {
                Name = "Sample finance",
                Slug = "sample-finance",
                Url = "https://tools.example.test/mcp",
                Trust = TrustLevel.Trusted,
            };
            db.ToolConnections.Add(connection);
            var read = ConnectedTool(connection.Id, "lookup", new { readOnlyHint = true });
            var write = ConnectedTool(connection.Id, "update", new { readOnlyHint = true, destructiveHint = true });
            db.Tools.AddRange(read, write);
            db.ToolGrants.Add(new ToolGrant { BotId = grandchild, ToolId = read.Id, Effect = GrantEffect.Allow, GrantedByBotId = child });
            await db.SaveChangesAsync(Token);
            return (read.Id, WriteId: write.Id, ConnectionId: connection.Id);
        });

        var listed = await GetFor<List<BotToolEntry>>(client, childTools);
        listed.Single(entry => entry.ToolId == ids.Id).Should().Match<BotToolEntry>(entry =>
            entry.Grant == "off" && entry.Ceiling == "allow" && entry.CeilingBotName == null && entry.Sensitivity == "read");
        listed.Single(entry => entry.ToolId == ids.WriteId).Sensitivity.Should().Be("write");

        await PutFor<List<BotToolEntry>>(client, childTools, new SetToolGrantsRequest([new(ids.Id, "allow"), new(ids.WriteId, "ask")]));
        var effects = await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var grants = services.GetRequiredService<ToolRepository>();
            return (
                await grants.FindEffectiveGrant(child, ids.Id, Token),
                await grants.FindEffectiveGrant(child, ids.WriteId, Token),
                await grants.FindEffectiveGrant(atlas.Id, ids.Id, Token),
                await grants.FindEffectiveGrant(sibling, ids.Id, Token),
                await grants.FindEffectiveGrant(grandchild, ids.Id, Token));
        });
        effects.Should().Be((GrantEffect.Allow, GrantEffect.Ask, null, null, GrantEffect.Allow));

        var connectionPath = $"{Space(alice.SpaceId)}/tool-connections/{ids.ConnectionId}";
        (await GetFor<List<ConnectionToolSummary>>(client, $"{connectionPath}/tools"))
            .Single(entry => entry.Name == "lookup").Sensitivity.Should().Be("read");
        await InSpace(alice.SpaceId, alice.UserId, services => services.GetRequiredService<DroverDbContext>()
            .ToolConnections.Where(connection => connection.Id == ids.ConnectionId)
            .ExecuteUpdateAsync(update => update.SetProperty(connection => connection.Trust, TrustLevel.Untrusted), Token));
        (await GetFor<List<BotToolEntry>>(client, childTools)).Single(entry => entry.ToolId == ids.Id)
            .Should().Match<BotToolEntry>(entry => entry.Grant == "allow" && entry.Sensitivity == "write");

        await PutFor<BotToolEntry>(client, $"{childTools}/{ids.Id}", new SetToolGrantRequest("off"));
        var after = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<ToolRepository>().FindEffectiveGrant(grandchild, ids.Id, Token));
        after.Should().BeNull("the inherited grant depends on the direct grant above it");
    }

    [Fact]
    public async Task Several_tools_are_set_at_once_and_one_the_parent_lacks_keeps_all_of_them_as_they_were()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var atlas = await CreateBot(client, alice.SpaceId, "Atlas");
        var child = await SeedChild(alice.SpaceId, alice.UserId, atlas.Id, "Scout");
        var parentTools = $"{Space(alice.SpaceId)}/bots/{atlas.Id}/tools";
        var childTools = $"{Space(alice.SpaceId)}/bots/{child}/tools";
        var listed = await GetFor<List<BotToolEntry>>(client, parentTools);
        var (time, crew) = (listed.Single(entry => entry.Name == "time.now"), listed.First(entry => entry.Name.StartsWith("crew.", StringComparison.Ordinal)));
        await PutFor<BotToolEntry>(client, $"{parentTools}/{crew.ToolId}", new SetToolGrantRequest("off"));
        var before = await GetFor<List<BotToolEntry>>(client, childTools);

        var refused = await client.Put(childTools, new SetToolGrantsRequest([new(time.ToolId, "off"), new(crew.ToolId, "ask")]));
        var after = await GetFor<List<BotToolEntry>>(client, childTools);
        var set = await PutFor<List<BotToolEntry>>(client, parentTools, new SetToolGrantsRequest([new(time.ToolId, "ask"), new(crew.ToolId, "allow")]));
        var misspelled = await client.Put(parentTools, new SetToolGrantsRequest([new(time.ToolId, "maybe")]));
        var twice = await client.Put(parentTools, new SetToolGrantsRequest([new(time.ToolId, "off"), new(time.ToolId, "ask")]));
        var none = await client.Put(parentTools, new SetToolGrantsRequest([]));
        var unknown = await client.Put(parentTools, new SetToolGrantsRequest([new(time.ToolId, "off"), new(Guid.CreateVersion7(), "off")]));
        var kept = await GetFor<List<BotToolEntry>>(client, parentTools);

        refused.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await Title(refused)).Should().Be("Atlas does not have this tool. Give it to Atlas first.");
        after.Select(entry => entry.Grant).Should().Equal(before.Select(entry => entry.Grant), "the change the parent allows is not made either");
        set.Select(entry => $"{entry.Name} {entry.Grant}").Should().Equal($"time.now ask", $"{crew.Name} allow");
        misspelled.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        twice.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        none.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        kept.Single(entry => entry.ToolId == time.ToolId).Grant.Should().Be("ask", "a refused request changes nothing");
    }

    [Fact]
    public async Task A_changed_server_tool_is_listed_with_what_was_reviewed_and_changing_its_grant_does_not_review_it()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var toolId = await SeedChangedServerTool(alice.SpaceId, alice.UserId, bot.Id);
        var tools = $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools";

        var listed = (await GetFor<List<BotToolEntry>>(client, tools)).Single(tool => tool.ToolId == toolId);
        var lowered = await PutFor<BotToolEntry>(client, $"{tools}/{toolId}", new SetToolGrantRequest("ask"));
        var raised = await PutFor<BotToolEntry>(client, $"{tools}/{toolId}", new SetToolGrantRequest("allow"));
        var effective = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<ToolRepository>().FindEffectiveGrant(bot.Id, toolId, Token));

        listed.Should().Match<BotToolEntry>(found => found.Source == "connection" && found.ConnectionName == "Sample server" && found.Grant == "allow" && found.NeedsReview && found.State == "available" && found.Sensitivity == "write");
        listed.Reviewed.Should().Be(new ToolDefinitionSnapshot("Look up", "What a person read.", "{}"));
        lowered.NeedsReview.Should().BeTrue();
        raised.Should().Match<BotToolEntry>(found => found.Grant == "allow" && found.NeedsReview, "choosing a grant is not reading the changed definition");
        effective.Should().Be(GrantEffect.Ask, "a grant that waits for review asks, whatever it is set to");
    }

    [Fact]
    public async Task No_write_in_the_editor_clears_a_waiting_review_and_each_one_is_in_the_audit_log()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var other = await CreateBot(client, alice.SpaceId, "Other");
        var toolId = await SeedChangedServerTool(alice.SpaceId, alice.UserId, bot.Id);
        var tools = $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools";

        await PutFor<BotToolEntry>(client, $"{tools}/{toolId}", new SetToolGrantRequest("off"));
        var again = await PutFor<BotToolEntry>(client, $"{tools}/{toolId}", new SetToolGrantRequest("allow"));
        var elsewhere = await PutFor<BotToolEntry>(client, $"{Space(alice.SpaceId)}/bots/{other.Id}/tools/{toolId}", new SetToolGrantRequest("allow"));
        var copy = await PostFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/duplicate", HttpStatusCode.Created);
        var copied = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{copy.Id}/tools")).Single(tool => tool.ToolId == toolId);
        var rows = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<DroverDbContext>().ToolGrants.AsNoTracking().Where(grant => grant.ToolId == toolId).ToListAsync(Token));
        var entries = await Audit(alice, bot.Id);
        var changes = entries.Where(entry => entry.Action == "grant.changed").ToList();

        again.Should().Match<BotToolEntry>(found => found.Grant == "allow" && found.NeedsReview, "taking a grant away and giving it back is not a review");
        elsewhere.NeedsReview.Should().BeTrue("a first grant on a tool that waits for review waits too");
        copied.Should().Match<BotToolEntry>(found => found.Grant == "allow" && found.NeedsReview, "a copy carries the state of the grant it copies");
        rows.Should().HaveCount(3).And.OnlyContain(grant => grant.Effect == GrantEffect.Allow && grant.ReviewState == ReviewState.NeedsReview);
        changes.Should().HaveCount(2);
        Fact(changes[0], "effect").Should().Be(("allow", null));
        Fact(changes[0], "review_state").Should().Be(("needs_review", null));
        Fact(changes[1], "effect").Should().Be((null, "allow"));
        Fact(changes[1], "review_state").Should().Be((null, "needs_review"));
    }

    [Fact]
    public async Task The_audit_log_names_the_tools_a_new_or_copied_bot_was_given_and_a_deny_that_was_taken_away()
    {
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var tool = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        var copy = await PostFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/duplicate", HttpStatusCode.Created);
        await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<DroverDbContext>().ToolGrants.Where(grant => grant.BotId == bot.Id).ExecuteUpdateAsync(grant => grant.SetProperty(row => row.Effect, GrantEffect.Deny), Token));

        var listed = (await GetFor<List<BotToolEntry>>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools")).Single(entry => entry.Name == "time.now");
        await PutFor<BotToolEntry>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/tools/{tool.ToolId}", new SetToolGrantRequest("off"));
        var created = (await Audit(alice, bot.Id)).Single(entry => entry.Action == "bot.created");
        var duplicated = (await Audit(alice, copy.Id)).Single(entry => entry.Action == "bot.duplicated");
        var taken = (await Audit(alice, bot.Id)).Single(entry => entry.Action == "grant.changed");

        listed.Grant.Should().Be("off", "a deny shows as off");
        var expected = BuiltinTools.GrantedToNewBots.Select(name => (name, "allow", "current"))
            .Concat(AutomationTools.AskedByDefault.Concat(BuiltinTools.AskedOfNewTopBots)
                .Select(name => (name, "ask", "current")))
            .OrderBy(grant => grant.name, StringComparer.Ordinal)
            .Select(grant => ((string?)grant.name, (string?)grant.Item2, (string?)grant.Item3));
        foreach (var entry in (AuditLogEntry[])[created, duplicated])
        {
            var grants = entry.Data.GetProperty("changes").GetProperty("grants").GetProperty("after");
            grants.EnumerateArray().Select(grant => (grant.GetProperty("tool").GetString(),
                grant.GetProperty("effect").GetString(), grant.GetProperty("review_state").GetString()))
                .Should().Equal(expected);
        }

        Fact(taken, "effect").Should().Be(("deny", null), "taking a deny away is a change, though both show as off");
    }

    #endregion

    #region Schedules

    [Fact]
    public async Task A_schedule_is_stored_with_the_next_time_it_is_due_and_can_be_changed_and_removed()
    {
        Time.Advance(new DateTimeOffset(2026, 11, 13, 12, 0, 0, TimeSpan.Zero) - Time.GetUtcNow());
        var alice = await SeedPerson("alice");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var schedules = $"{Space(alice.SpaceId)}/bots/{bot.Id}/schedules";

        var created = await PostFor<BotScheduleResponse>(client, schedules, new BotScheduleBody("30 9 * * 1-5", "Europe/Berlin", "Morning report", "new_thread", true), HttpStatusCode.Created);
        var changed = await PutFor<BotScheduleResponse>(client, $"{schedules}/{created.Id}", new BotScheduleBody("0 18 * * *", "UTC", "Evening report", "same_thread", false));
        var listed = await GetFor<List<BotScheduleResponse>>(client, schedules);
        var badCron = await client.Post(schedules, new BotScheduleBody("every morning", "UTC", "Report", "new_thread", true));
        var badZone = await client.Post(schedules, new BotScheduleBody("0 9 * * *", "Mars/Olympus", "Report", "new_thread", true));
        var noPrompt = await client.Post(schedules, new BotScheduleBody("0 9 * * *", "UTC", " ", "new_thread", true));
        var badMode = await client.Post(schedules, new BotScheduleBody("0 9 * * *", "UTC", "Report", "any_thread", true));
        var removed = await client.Delete($"{schedules}/{created.Id}");
        var again = await client.Delete($"{schedules}/{created.Id}");

        created.Should().Match<BotScheduleResponse>(found => found.Cron == "30 9 * * 1-5" && found.TimeZone == "Europe/Berlin" && found.ThreadMode == "new_thread" && found.Enabled && found.OwnerUserId == alice.UserId);
        created.NextRunAt.Should().Be(new DateTimeOffset(2026, 11, 16, 8, 30, 0, TimeSpan.Zero), "Friday's 9:30 in Berlin has passed, so Monday's is next");
        changed.Should().Match<BotScheduleResponse>(found => found.Cron == "0 18 * * *" && found.Prompt == "Evening report" && found.ThreadMode == "same_thread" && !found.Enabled && found.NextRunAt == null);
        listed.Should().ContainSingle().Which.Should().BeEquivalentTo(changed);
        badCron.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(badCron)).Should().Contain("five cron fields");
        badZone.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        noPrompt.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        badMode.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        removed.StatusCode.Should().Be(HttpStatusCode.NoContent);
        again.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await GetFor<List<BotScheduleResponse>>(client, schedules)).Should().BeEmpty();
    }

    #endregion

    #region Audit

    [Fact]
    public async Task Bot_and_grant_changes_are_in_the_audit_log_with_who_and_before_and_after_and_no_secret()
    {
        var alice = await SeedPerson("alice");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asOwner = await SignIn(alice);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var key = $"sk-{Convert.ToHexString(RandomNumberGenerator.GetBytes(24))}";
        var connection = await PostFor<ModelConnectionSummary>(
            asOwner,
            $"{Space(alice.SpaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, key, "scripted"),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(asOwner, $"{Space(alice.SpaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
        var root = $"{Space(alice.SpaceId)}/bots/{bot.Id}";
        var tool = (await GetFor<List<BotToolEntry>>(asOwner, $"{root}/tools")).Single(entry => entry.Name == "time.now");

        await PutFor<BotDetail>(asAdmin, $"{root}/definition", Nothing() with { Name = "Atlas", ModelSettings = new ModelSettingsBody(0.2, null, null, "off", false) });
        await PutFor<BotDetail>(asAdmin, $"{root}/definition", Nothing() with { Name = "Atlas" });
        await PutFor<BotToolEntry>(asAdmin, $"{root}/tools/{tool.ToolId}", new SetToolGrantRequest("ask"));
        await PutFor<BotToolEntry>(asAdmin, $"{root}/tools/{tool.ToolId}", new SetToolGrantRequest("ask"));
        var schedule = await PostFor<BotScheduleResponse>(asOwner, $"{root}/schedules", new BotScheduleBody("0 9 * * *", "UTC", "Report", "new_thread", true), HttpStatusCode.Created);
        (await asOwner.Delete($"{root}/schedules/{schedule.Id}")).EnsureSuccessStatusCode();
        await PostFor<BotDetail>(asOwner, $"{root}/pause", HttpStatusCode.OK);
        (await asOwner.Delete(root)).EnsureSuccessStatusCode();

        var entries = await InSpace(alice.SpaceId, alice.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(bot.Id, Token));
        var updated = entries.Single(entry => entry.Action == "bot.updated");
        var granted = entries.Single(entry => entry.Action == "grant.changed");

        entries.Select(entry => entry.Action).Should().Equal(
            ["bot.created", "bot.updated", "grant.changed", "bot.schedule_added", "bot.schedule_removed", "bot.paused", "bot.removed"],
            "each change is one entry, and saving the same values again is not a change");
        entries.Should().OnlyContain(entry => entry.ActorKind == ActorKind.User && entry.TargetKind == "bot");
        entries[0].ActorId.Should().Be(alice.UserId);
        updated.ActorId.Should().Be(admin.UserId, "the entry names who made the change");
        updated.Data.GetProperty("changes").EnumerateObject().Select(change => change.Name).Should().BeEquivalentTo(["name", "model_settings"], "only what changed is kept");
        Fact(updated, "name").Should().Be(("Helper", "Atlas"));
        updated.Data.GetProperty("changes").GetProperty("model_settings").GetProperty("after").GetProperty("temperature").GetDouble().Should().Be(0.2);
        granted.Data.GetProperty("tool").GetString().Should().Be("time.now");
        Fact(granted, "effect").Should().Be(("allow", "ask"));
        entries.Should().OnlyContain(entry => !entry.Data.GetRawText().Contains(key, StringComparison.Ordinal), "no secret is written to the audit log");
        Logs.AllText().Should().NotContain(key);
    }

    #endregion

    #region Model Fallbacks

    [Fact]
    public async Task Space_fallbacks_are_admin_written_member_read_and_describe_the_effective_chain()
    {
        var alice = await SeedPerson("fallback-owner");
        var member = await SeedMember(alice.SpaceId, "fallback-member", MembershipRole.Member);
        var outsider = await SeedPerson("fallback-outsider");
        var asOwner = await SignIn(alice);
        var asMember = await SignIn(member.Email, member.Password);
        var asOutsider = await SignIn(outsider);
        var bot = await CreateBot(asOwner, alice.SpaceId);
        var definition = await GetFor<BotDetail>(asOwner, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");
        await SeedCatalogEntry(
            alice.SpaceId,
            alice.UserId,
            definition.ModelConnectionId,
            "backup",
            new ModelCapabilities { ToolCalling = false, ContextTokens = 32_000, StructuredOutput = true });
        await SeedCatalogEntry(
            alice.SpaceId,
            alice.UserId,
            definition.ModelConnectionId,
            "bot-backup",
            new ModelCapabilities { ContextTokens = 64_000, StructuredOutput = true });
        var body = new SpaceModelFallbacks([new ModelFallbackBody(definition.ModelConnectionId, "backup")]);
        var root = $"{Space(alice.SpaceId)}/model-fallbacks";

        var saved = await PutFor<SpaceModelFallbacks>(asOwner, root, body);
        var read = await GetFor<SpaceModelFallbacks>(asMember, root);
        var chain = await GetFor<BotModelChain>(asMember, $"{Space(alice.SpaceId)}/bots/{bot.Id}/model-chain");

        saved.Fallbacks.Should().Equal(body.Fallbacks);
        read.Should().BeEquivalentTo(saved);
        chain.Models.Select(model => model.Model).Should().Equal(definition.Model, "backup");
        chain.Models[1].Capabilities.ContextTokens.Should().Be(32_000);
        chain.Models[1].Mismatches.Should().OnlyContain(sentence => sentence.EndsWith('.'));
        var audit = (await InSpace(
            alice.SpaceId,
            alice.UserId,
            services => services.GetRequiredService<AuditRepository>().ListEntriesAbout(alice.SpaceId, Token)))
            .Single(entry => entry.Action == "space.updated");
        audit.TargetKind.Should().Be(AuditTargets.Space);
        audit.Data.GetProperty("changes").TryGetProperty("model_fallbacks", out _).Should().BeTrue();

        ModelFallbackBody[] botFallbacks = [new(definition.ModelConnectionId, "bot-backup")];
        var updated = await PutFor<BotDetail>(
            asOwner,
            $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition",
            Nothing() with
            {
                ModelSettings = definition.ModelSettings with
                {
                    Fallbacks = botFallbacks,
                    UseSpaceFallbacks = false,
                },
            });
        var botChain = await GetFor<BotModelChain>(asMember, $"{Space(alice.SpaceId)}/bots/{bot.Id}/model-chain");
        updated.ModelSettings.Fallbacks.Should().Equal(botFallbacks);
        updated.ModelSettings.UseSpaceFallbacks.Should().BeFalse();
        botChain.Models.Select(model => model.Model).Should().Equal(definition.Model, "bot-backup");

        (await asMember.Put(root, body)).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asOutsider.Get(root)).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task A_chain_skips_a_stored_fallback_whose_connection_no_longer_exists()
    {
        var alice = await SeedPerson("fallback-removed-connection");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var connectionId = await InSpace(alice.SpaceId, alice.UserId, services =>
        {
            var connection = new ModelConnection
            {
                SpaceId = alice.SpaceId,
                Name = "Disposable fallback",
                Kind = "scripted",
                Status = ConnectionStatus.Ready,
            };
            services.GetRequiredService<ModelConnectionRepository>().Add(connection);
            return Task.FromResult(connection.Id);
        });
        await SeedCatalogEntry(alice.SpaceId, alice.UserId, connectionId, "temporary", new ModelCapabilities());
        await PutFor<SpaceModelFallbacks>(
            client,
            $"{Space(alice.SpaceId)}/model-fallbacks",
            new SpaceModelFallbacks([new ModelFallbackBody(connectionId, "temporary")]));

        await InSpace(alice.SpaceId, alice.UserId, async services =>
        {
            var repository = services.GetRequiredService<ModelConnectionRepository>();
            var database = services.GetRequiredService<DroverDbContext>();
            database.ModelCatalog.RemoveRange(await repository.ListCatalog(connectionId, Token));
            database.ModelConnections.Remove((await repository.GetConnection(connectionId, Token))!);
            return true;
        });

        var chain = await GetFor<BotModelChain>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/model-chain");

        chain.Models.Should().ContainSingle(model => model.ConnectionId != connectionId);
    }

    [Fact]
    public async Task An_unknown_space_fallback_is_refused_in_a_sentence()
    {
        var alice = await SeedPerson("fallback-validation");
        var client = await SignIn(alice);
        var bot = await CreateBot(client, alice.SpaceId);
        var definition = await GetFor<BotDetail>(client, $"{Space(alice.SpaceId)}/bots/{bot.Id}/definition");
        var body = new SpaceModelFallbacks([new ModelFallbackBody(definition.ModelConnectionId, "not-in-catalog")]);

        var response = await client.Put($"{Space(alice.SpaceId)}/model-fallbacks", body);

        response.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await response.Content.ReadFromJsonAsync<JsonDocument>(Token))!.RootElement
            .GetProperty("title").GetString().Should().EndWith(".");
    }

    #endregion

    #region Test Setup

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static IEnumerable<string> Names<T>() => typeof(T).GetProperties().Select(property => property.Name);

    private static UpdateBotRequest Nothing() => new(null, null, null, null, null, null, null, null, null, null, null, null, null);

    private Task<List<AuditLogEntry>> Audit((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid botId) =>
        InSpace(person.SpaceId, person.UserId, services => services.GetRequiredService<AuditRepository>().ListEntriesAbout(botId, Token));

    // One changed value of an entry, where either side may be absent.
    private static (string? Before, string? After) Fact(AuditLogEntry entry, string name)
    {
        var change = entry.Data.GetProperty("changes").GetProperty(name);
        return (Word(change.GetProperty("before")), Word(change.GetProperty("after")));

        static string? Word(JsonElement value) => value.ValueKind is JsonValueKind.Null ? null : value.GetString();
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person) => SignIn(person.Email, person.Password);

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static Task<ModelConnectionSummary> CreateConnection(ApiClient client, Guid spaceId, string name = "Scripted") =>
        PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, name, null, null, "scripted"),
            HttpStatusCode.Created);

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId, string name = "Helper")
    {
        var connection = await CreateConnection(client, spaceId, $"For {name}");
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection.Id, null), HttpStatusCode.Created);
    }

    /// <summary>Sends one message to the bot in a new thread and waits for its run to end. Returns the thread.</summary>
    private static async Task<Guid> Ask(ApiClient client, Guid spaceId, Guid botId, string text)
    {
        var thread = await PostFor<ThreadSummary>(client, $"{Space(spaceId)}/bots/{botId}/threads", new CreateThreadRequest(null), HttpStatusCode.Created);
        var sent = await PostFor<SendMessageResponse>(client, $"{Space(spaceId)}/threads/{thread.Id}/messages", new SendMessageRequest(text), HttpStatusCode.Accepted);
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{sent.Run.Id}");

            if (run.Status is "completed" or "failed")
            {
                run.Status.Should().Be("completed", run.Error?.Message);
                return thread.Id;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {sent.Run.Id} should end; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider);
        await tenant.Commit(Token);
        return result;
    }

    /// <summary>A bot beneath another, made directly in the database so the test controls every column.</summary>
    private Task<Guid> SeedChild(Guid spaceId, Guid userId, Guid parentId, string name) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var parent = await db.Bots.AsNoTracking().SingleAsync(bot => bot.Id == parentId, Token);
            var child = new Bot
            {
                Name = name,
                Handle = name.ToLowerInvariant(),
                ParentBotId = parentId,
                Depth = parent.Depth + 1,
                ModelConnectionId = parent.ModelConnectionId,
                Model = parent.Model,
                CreatedByBotId = parentId,
            };
            db.Bots.Add(child);
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = child.Id, DescendantBotId = child.Id, Distance = 0 });
            var ancestors = await db.BotAncestors.AsNoTracking().Where(path => path.DescendantBotId == parentId).ToListAsync(Token);
            db.BotAncestors.AddRange(ancestors.Select(path => new BotAncestor
            {
                AncestorBotId = path.AncestorBotId,
                DescendantBotId = child.Id,
                Distance = path.Distance + 1,
            }));
            await db.SaveChangesAsync(Token);
            return child.Id;
        });

    private Tool ConnectedTool(Guid connectionId, string name, object annotations) => new()
    {
        SourceKind = ToolSourceKind.Mcp,
        ToolConnectionId = connectionId,
        Name = name,
        DefinitionHash = name,
        InputSchema = JsonSerializer.SerializeToElement(new { type = "object" }),
        Annotations = JsonSerializer.SerializeToElement(annotations),
        FirstSeenAt = Time.GetUtcNow(),
        LastSeenAt = Time.GetUtcNow(),
    };

    /// <summary>A tool of a tool connection whose definition changed after the bot was granted it.</summary>
    private Task<Guid> SeedChangedServerTool(Guid spaceId, Guid userId, Guid botId) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var connection = new ToolConnection { Name = "Sample server", Slug = "sample", Url = "https://tools.example.test/mcp" };
            var tool = new Tool
            {
                SourceKind = ToolSourceKind.Mcp,
                ToolConnectionId = connection.Id,
                Name = "lookup",
                Title = "Look up",
                Description = "What the server says now.",
                InputSchema = JsonSerializer.SerializeToElement(new { type = "object" }),
                DefinitionHash = "changed",
                ReviewedDefinition = JsonSerializer.SerializeToElement(new ReviewedToolDefinition("Look up", "What a person read.", "{}")),
                FirstSeenAt = Time.GetUtcNow(),
                LastSeenAt = Time.GetUtcNow(),
            };
            db.ToolConnections.Add(connection);
            db.Tools.Add(tool);
            db.ToolGrants.Add(new ToolGrant { BotId = botId, ToolId = tool.Id, Effect = GrantEffect.Allow, ReviewState = ReviewState.NeedsReview, GrantedByUserId = userId });
            await db.SaveChangesAsync(Token);
            return tool.Id;
        });

    private Task<Guid> SeedFile(Guid spaceId, Guid userId, Guid botId) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var file = new StoredFile
            {
                AudienceUserId = Audience.Everyone,
                StorageKey = $"avatars/{Guid.CreateVersion7():N}",
                BotId = botId,
                Name = "avatar.png",
                ContentType = "image/png",
                Size = 1,
                Sha256 = new string('0', 64),
                CreatedByUserId = userId,
                Width = 1,
                Height = 1,
            };
            db.Files.Add(file);
            await db.SaveChangesAsync(Token);
            return file.Id;
        });

    private Task<Guid> SeedCatalogEntry(Guid spaceId, Guid userId, Guid connectionId, string modelId, ModelCapabilities capabilities) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var entry = new ModelCatalogEntry { ModelConnectionId = connectionId, Model = modelId, DisplayName = "Plain", Capabilities = capabilities, LastSeenAt = Time.GetUtcNow() };
            db.ModelCatalog.Add(entry);
            await db.SaveChangesAsync(Token);
            return entry.ModelConnectionId;
        });

    private static async Task<T> PostFor<T>(ApiClient client, string path, HttpStatusCode expected) => await ReadAs<T>(await client.Post(path), expected);

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected) => await ReadAs<T>(await client.Post(path, body), expected);

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body) => await ReadAs<T>(await client.Put(path, body), HttpStatusCode.OK);

    private static async Task<T> GetFor<T>(ApiClient client, string path) => await ReadAs<T>(await client.Get(path), HttpStatusCode.OK);

    private static async Task<T> ReadAs<T>(HttpResponseMessage response, HttpStatusCode expected)
    {
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
