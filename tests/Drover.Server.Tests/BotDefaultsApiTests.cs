namespace Drover.Server.Tests;

/// <summary>
/// A space's bot defaults through the HTTP API over real PostgreSQL: a new bot starts from them, changing one changes no
/// bot already there unless it locks a default below it, "Apply to all bots" lists what it will change and then changes
/// exactly that, a locked default is a ceiling no bot stays above, only owners and admins change them, and every change
/// is in the audit log.
/// </summary>
public sealed class BotDefaultsApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly MemorySandboxProvider sandboxes = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));
        services.AddSingleton<ISandboxProvider>(sandboxes);
        services.AddSandboxTools();
    }

    #endregion

    #region New Bots

    [Fact]
    public async Task A_new_bot_starts_with_the_space_default_model_memory_voice_sandbox_and_limits()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var first = await AddConnection(client, owner.SpaceId, "First");
        var second = await AddConnection(client, owner.SpaceId, "Second");
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "reader", new ModelCapabilities { TextToSpeech = true });
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "caller", new ModelCapabilities { RealtimeVoice = true });
        var voice = new BotVoiceBody(new VoiceChoiceBody(second, "reader", "nova"), new VoiceChoiceBody(second, "caller"));
        var defaults = Plain() with
        {
            ModelConnectionId = second,
            Model = "space-model",
            MemoryEnabled = true,
            Voice = voice,
            SandboxPolicy = "subtree",
            SandboxNetwork = "open",
            MaxSteps = 12,
            MaxTokens = 40_000,
            MaxDelegations = 2,
        };
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(defaults));

        var unnamed = await PostFor<BotSummary>(client, $"{Space(owner.SpaceId)}/bots", new CreateBotRequest("Unnamed", "Help.", Guid.Empty, null));
        var named = await PostFor<BotSummary>(client, $"{Space(owner.SpaceId)}/bots", new CreateBotRequest("Named", "Help.", first, "scripted"));
        var fromDefaults = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{unnamed.Id}/definition");
        var withOwnModel = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{named.Id}/definition");

        fromDefaults.Should().Match<BotDetail>(bot => bot.ModelConnectionId == second && bot.Model == "space-model"
            && bot.MemorySettings.Enabled
            && bot.SandboxPolicy == "subtree" && bot.SandboxSettings.Network == "open" && !bot.SandboxSettings.Desktop
            && bot.RunLimits.MaxSteps == 12 && bot.RunLimits.MaxTokens == 40_000 && bot.RunLimits.MaxDelegations == 2);
        fromDefaults.Voice.Should().BeEquivalentTo(voice);
        withOwnModel.Should().Match<BotDetail>(bot => bot.ModelConnectionId == first && bot.Model == "scripted"
            && bot.MemorySettings.Enabled && bot.SandboxPolicy == "subtree" && bot.RunLimits.MaxSteps == 12,
            "a model the maker names wins, and everything else still starts from the space");
    }

    [Fact]
    public async Task A_blank_token_default_inherits_the_effective_ceiling_when_applied()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}";
        var defaults = Defaults(owner.SpaceId);

        await PutFor<BotDetail>(client, $"{route}/definition", Nothing() with
        {
            RunLimits = new RunLimitsBody(null, 500, null),
        });
        await PutFor<SpaceBotDefaultsResponse>(client, defaults, new SetBotDefaultsRequest(Plain() with
        {
            LimitsChangeable = false,
        }));
        var preview = await GetFor<BotDefaultsPreview>(client, $"{defaults}/apply/limits");
        (await client.Post($"{defaults}/apply", new ApplyBotDefaultsRequest("limits", preview.Fingerprint)))
            .EnsureSuccessStatusCode();

        var applied = await GetFor<BotDetail>(client, $"{route}/definition");
        applied.RunLimits.MaxTokens.Should().BeNull();
        (await GetFor<BotRunLimitOptions>(client, $"{route}/limits/options")).MaxTokens.Should().Be(int.MaxValue);

        await PutFor<SpaceBotDefaultsResponse>(client, defaults, new SetBotDefaultsRequest(Plain() with
        {
            MaxTokens = 1000,
            LimitsChangeable = false,
        }));

        (await GetFor<BotRunLimitOptions>(client, $"{route}/limits/options")).MaxTokens.Should().Be(1000);
        var aboveCeiling = await client.Put($"{route}/definition", Nothing() with
        {
            RunLimits = new RunLimitsBody(null, 1001, null),
        });
        aboveCeiling.StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    [Fact]
    public async Task Changing_a_default_changes_no_bot_already_there()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");

        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true, MaxSteps = 5 }));
        var read = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition");

        read.MemorySettings.Enabled.Should().BeFalse();
        read.RunLimits.MaxSteps.Should().BeNull();
    }

    [Fact]
    public async Task A_default_that_names_nothing_or_a_connection_of_another_space_is_refused_in_words()
    {
        var owner = await SeedPerson("owner");
        var stranger = await SeedPerson("stranger");
        var client = await SignIn(owner);
        var strangers = await AddConnection(await SignIn(stranger), stranger.SpaceId, "Theirs");

        var named = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { SandboxPolicy = "named" }));
        var allowlist = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { SandboxPolicy = "private", SandboxNetwork = "allowlist" }));
        var elsewhere = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { ModelConnectionId = strangers, Model = "scripted" }));
        var unknown = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { SandboxPolicy = "everyone" }));

        named.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        allowlist.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        elsewhere.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(elsewhere)).Should().Be("Choose a model connection of this space.");
        unknown.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await GetFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId))).Defaults.Should().Be(Plain() with { SandboxPolicy = "none" });
    }

    [Fact]
    public async Task A_default_voice_that_fails_its_check_is_left_off_a_new_bot_and_a_missing_default_connection_falls_back()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var first = await AddConnection(client, owner.SpaceId, "First");
        var second = await AddConnection(client, owner.SpaceId, "Second");
        var third = await AddConnection(client, owner.SpaceId, "Third");
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "reader", new ModelCapabilities { TextToSpeech = true });
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "caller", new ModelCapabilities { RealtimeVoice = true });
        var voice = new BotVoiceBody(new VoiceChoiceBody(second, "reader", "nova"), new VoiceChoiceBody(second, "caller"));
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { ModelConnectionId = third, Model = "gone-model", Voice = voice }));
        await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelCatalog.Remove(await db.ModelCatalog.SingleAsync(entry => entry.Model == "reader", Token));
            db.ModelConnections.Remove(await db.ModelConnections.SingleAsync(connection => connection.Id == third, Token));
            await db.SaveChangesAsync(Token);
            return true;
        });

        var made = await PostFor<BotSummary>(client, $"{Space(owner.SpaceId)}/bots", new CreateBotRequest("Unnamed", "Help.", Guid.Empty, null));
        var read = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{made.Id}/definition");

        read.Voice.Should().BeEquivalentTo(new BotVoiceBody(null, new VoiceChoiceBody(second, "caller")),
            "a voice slot that no longer passes its check is left to the space's voice, and the other is kept");
        new[] { first, second }.Should().Contain(read.ModelConnectionId, "the default connection is gone, so the bot starts on one the space still has");
        read.Model.Should().NotBe("gone-model");
    }

    #endregion

    #region Locked Defaults

    [Fact]
    public async Task Locking_memory_and_the_sandbox_brings_every_looser_bot_down_in_the_same_save_and_retires_its_sandbox()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var old = await CreateBot(client, owner.SpaceId, "Old");
        var strict = await CreateBot(client, owner.SpaceId, "Strict");
        var oldRoute = $"{Space(owner.SpaceId)}/bots/{old.Id}";
        await PutFor<BotDetail>(client, $"{oldRoute}/definition", Nothing() with
        {
            MemorySettings = new MemorySettingsBody(true, "summarization", null, null),
            SandboxPolicy = "private",
            SandboxSettings = new SandboxSettingsBody("open", [], null, Desktop: true),
        });
        (await client.Post($"{oldRoute}/sandbox/commands", new SandboxCommandRequest("true"))).EnsureSuccessStatusCode();
        var before = sandboxes.Made.Last();
        var locked = Plain() with { SandboxPolicy = "private", MemoryChangeable = false, SandboxChangeable = false };

        var preview = await PostOk<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/preview", locked);
        var unseen = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked));
        var unchanged = await GetFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId));
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked, preview.Fingerprint));
        var oldAfter = await GetFor<BotDetail>(client, $"{oldRoute}/definition");
        var strictAfter = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{strict.Id}/definition");
        var live = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<SandboxRepository>().FindLiveForOwner(old.Id, Token));
        (await client.Post($"{oldRoute}/sandbox/commands", new SandboxCommandRequest("true"))).EnsureSuccessStatusCode();
        var after = sandboxes.Made.Last();

        before.Should().Match<SandboxSpec>(spec => spec.Desktop && spec.Network.Access == NetworkAccess.Open);
        preview.Changes.Should().Equal(new BotDefaultsChange(old.Id, "Old", "Remembers people; Own sandbox, open internet, with a screen", "Remembers nothing; Own sandbox, no network"));
        unseen.StatusCode.Should().Be(HttpStatusCode.Conflict, "a save that changes bots needs the list the person saw");
        unchanged.Defaults.Should().Be(Plain() with { SandboxPolicy = "none" });
        oldAfter.Should().Match<BotDetail>(bot => !bot.MemorySettings.Enabled && bot.SandboxPolicy == "private"
            && bot.SandboxSettings.Network == "off" && !bot.SandboxSettings.Desktop);
        strictAfter.Should().Match<BotDetail>(bot => !bot.MemorySettings.Enabled && bot.SandboxPolicy == "none", "a bot under the ceiling is not touched");
        live.Should().BeNull("the sandbox made with a screen and the open internet is retired");
        after.Should().Match<SandboxSpec>(spec => !spec.Desktop && spec.Network.Access == NetworkAccess.Off,
            "the next use makes a sandbox with the lowered settings");

        var rows = await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var audit = services.GetRequiredService<AuditRepository>();
            return (await audit.ListEntriesAbout(owner.SpaceId, Token)).Concat(await audit.ListEntriesAbout(old.Id, Token)).Concat(await audit.ListEntriesAbout(strict.Id, Token)).ToList();
        });
        rows.Should().ContainSingle(row => row.Action == BotDefaultsService.ChangedAction).Which.Data.GetRawText().Should().Contain(old.Id.ToString());
        rows.Where(row => row.Action == "bot.updated" && row.TargetId == old.Id).Should().HaveCount(2, "the person's edit and the lowering");
        rows.Where(row => row.Action == "bot.updated" && row.TargetId == strict.Id).Should().BeEmpty();
    }

    [Fact]
    public async Task One_save_can_unlock_run_limits_and_lock_memory()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var defaultsRoute = Defaults(owner.SpaceId);
        var botRoute = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<BotDetail>(client, botRoute, Nothing() with
        {
            MemorySettings = new MemorySettingsBody(true, "summarization", null, null),
            RunLimits = new RunLimitsBody(9, null, null),
        });
        var lockedLimits = Plain() with { LimitsChangeable = false, MaxSteps = 5 };
        await PutFor<SpaceBotDefaultsResponse>(client, defaultsRoute, new SetBotDefaultsRequest(lockedLimits));

        var lockedMemory = lockedLimits with { LimitsChangeable = true, MemoryChangeable = false };
        var preview = await PostOk<BotDefaultsPreview>(client, $"{defaultsRoute}/preview", lockedMemory);
        preview.Changes.Select(change => change.BotId).Should().Equal(bot.Id);

        await PutFor<SpaceBotDefaultsResponse>(
            client, defaultsRoute, new SetBotDefaultsRequest(lockedMemory, preview.Fingerprint));

        (await GetFor<SpaceBotDefaultsResponse>(client, defaultsRoute)).Defaults.Should().Be(lockedMemory);
        var stored = await GetFor<BotDetail>(client, botRoute);
        stored.MemorySettings.Enabled.Should().BeFalse();
        stored.RunLimits.MaxSteps.Should().Be(9);
    }

    [Fact]
    public async Task A_bot_stored_above_a_locked_default_cannot_be_saved_or_duplicated_until_it_is_brought_down()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}";
        var locked = Plain() with { MemoryChangeable = false };
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked));
        await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var stored = await db.Bots.SingleAsync(found => found.Id == bot.Id, Token);
            stored.MemorySettings = stored.MemorySettings with { Enabled = true };
            await db.SaveChangesAsync(Token);
            return true;
        });

        var renamed = await client.Put($"{route}/definition", Nothing() with { Name = "Renamed" });
        var copied = await client.Post($"{route}/duplicate");
        var preview = await PostOk<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/preview", locked);
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked, preview.Fingerprint));
        var renamedAfter = await PutFor<BotDetail>(client, $"{route}/definition", Nothing() with { Name = "Renamed" });
        var copy = await ReadAs<BotDetail>(await client.Post($"{route}/duplicate"), HttpStatusCode.Created);

        renamed.StatusCode.Should().Be(HttpStatusCode.BadRequest, "every save is checked whole, not only the part that changed");
        (await Title(renamed)).Should().Be(new BotDefaults { MemoryChangeable = false }.FindLooserMemory(true));
        copied.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a copy never starts looser than a locked default");
        preview.Changes.Select(change => change.BotId).Should().Equal(bot.Id);
        renamedAfter.Should().Match<BotDetail>(found => found.Name == "Renamed" && !found.MemorySettings.Enabled);
        copy.MemorySettings.Enabled.Should().BeFalse();
    }

    [Fact]
    public async Task A_bot_save_that_started_before_a_lock_save_cannot_commit_above_the_locked_ceiling()
    {
        var owner = await SeedPerson("owner");
        var lockingClient = await SignIn(owner);
        var editingClient = await SignIn(owner);
        var bot = await CreateBot(lockingClient, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        var loose = Plain() with
        {
            MemoryEnabled = true,
            SandboxPolicy = "private",
            SandboxNetwork = "open",
        };
        var strict = Plain() with
        {
            SandboxPolicy = "private",
            MemoryChangeable = false,
            SandboxChangeable = false,
        };
        await PutFor<SpaceBotDefaultsResponse>(
            lockingClient,
            Defaults(owner.SpaceId),
            new SetBotDefaultsRequest(loose));
        await PutFor<BotDetail>(lockingClient, route, Nothing() with
        {
            MemorySettings = new MemorySettingsBody(false, "summarization", null, null),
            SandboxPolicy = "private",
            SandboxSettings = new SandboxSettingsBody("off", [], null),
        });

        // Hold the lock save before it checks the bots. Hold the bot row so an unguarded edit checks the old
        // defaults but cannot write until after the lock save commits.
        await using var tree = await HoldTree(owner);
        await using var botRow = await HoldBotRow(owner, bot.Id);
        var locking = lockingClient.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(strict));
        await WaitForBlockedBy(tree.BackendPid);
        var editing = editingClient.Put(route, Nothing() with
        {
            MemorySettings = new MemorySettingsBody(true, "summarization", null, null),
            SandboxPolicy = "private",
            SandboxSettings = new SandboxSettingsBody("open", [], null),
        });
        await WaitForLockWaiters(2);

        await tree.Release();
        await ReadAs<SpaceBotDefaultsResponse>(await locking, HttpStatusCode.OK);
        await botRow.Release();
        var edit = await editing;
        var stored = await GetFor<BotDetail>(lockingClient, route);

        edit.StatusCode.Should().Be(
            HttpStatusCode.BadRequest,
            "the lock save committed before the older bot save could write");
        stored.Should().Match<BotDetail>(found => !found.MemorySettings.Enabled
            && found.SandboxPolicy == "private" && found.SandboxSettings.Network == "off");
    }

    [Fact]
    public async Task A_create_that_started_before_a_lock_save_reads_the_locked_defaults_after_the_save_commits()
    {
        var owner = await SeedPerson("owner");
        var lockingClient = await SignIn(owner);
        var creatingClient = await SignIn(owner);
        var connection = await AddConnection(lockingClient, owner.SpaceId, "Scripted");
        var loose = Plain() with
        {
            MemoryEnabled = true,
            SandboxPolicy = "private",
            SandboxNetwork = "open",
        };
        var strict = Plain() with
        {
            SandboxPolicy = "private",
            MemoryChangeable = false,
            SandboxChangeable = false,
        };
        await PutFor<SpaceBotDefaultsResponse>(
            lockingClient,
            Defaults(owner.SpaceId),
            new SetBotDefaultsRequest(loose));

        // An unguarded create reads the old defaults before it waits for its turn to count the bots.
        await using var tree = await HoldTree(owner);
        var locking = lockingClient.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(strict));
        await WaitForBlockedBy(tree.BackendPid);
        var creating = creatingClient.Post(
            $"{Space(owner.SpaceId)}/bots",
            new CreateBotRequest("Helper", "Help.", connection, "scripted"));
        await WaitForLockWaiters(2);

        await tree.Release();
        await ReadAs<SpaceBotDefaultsResponse>(await locking, HttpStatusCode.OK);
        var made = await ReadAs<BotSummary>(await creating, HttpStatusCode.Created);
        var stored = await GetFor<BotDetail>(lockingClient, $"{Space(owner.SpaceId)}/bots/{made.Id}/definition");

        stored.Should().Match<BotDetail>(found => !found.MemorySettings.Enabled
            && found.SandboxPolicy == "private" && found.SandboxSettings.Network == "off");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task A_bot_save_or_create_that_commits_first_makes_the_lock_preview_stale_and_the_retry_lowers_it(
        bool create)
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var lockingClient = await SignIn(owner);
        var connection = await AddConnection(client, owner.SpaceId, "Scripted");
        var loose = Plain() with
        {
            MemoryEnabled = true,
            SandboxPolicy = "private",
            SandboxNetwork = "open",
        };
        var strict = Plain() with
        {
            SandboxPolicy = "private",
            MemoryChangeable = false,
            SandboxChangeable = false,
        };
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(loose));
        var bot = create ? null : await CreateBot(client, owner.SpaceId, "Helper");

        if (bot is not null)
        {
            await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition", Nothing() with
            {
                MemorySettings = new MemorySettingsBody(false, "summarization", null, null),
                SandboxPolicy = "private",
                SandboxSettings = new SandboxSettingsBody("off", [], null),
            });
        }

        var stalePreview = await PostOk<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/preview", strict);

        await using var spaceRow = await HoldSpaceRow(owner);
        var savingBot = create
            ? client.Post(
                $"{Space(owner.SpaceId)}/bots",
                new CreateBotRequest("Helper", "Help.", connection, "scripted"))
            : client.Put(
                $"{Space(owner.SpaceId)}/bots/{bot!.Id}/definition",
                Nothing() with
                {
                    MemorySettings = new MemorySettingsBody(true, "summarization", null, null),
                    SandboxPolicy = "private",
                    SandboxSettings = new SandboxSettingsBody("open", [], null),
                });
        await WaitForBlockedBy(spaceRow.BackendPid);
        var savingLock = lockingClient.Put(
            Defaults(owner.SpaceId),
            new SetBotDefaultsRequest(strict, stalePreview.Fingerprint));
        await WaitForLockWaiters(2);
        await spaceRow.Release();

        if (create)
        {
            bot = await ReadAs<BotSummary>(await savingBot, HttpStatusCode.Created);
        }
        else
        {
            await ReadAs<BotDetail>(await savingBot, HttpStatusCode.OK);
        }

        var current = await ReadAs<BotDefaultsPreview>(await savingLock, HttpStatusCode.Conflict);
        await PutFor<SpaceBotDefaultsResponse>(
            client,
            Defaults(owner.SpaceId),
            new SetBotDefaultsRequest(strict, current.Fingerprint));
        var stored = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{bot!.Id}/definition");

        stalePreview.Changes.Should().BeEmpty();
        current.Changes.Select(change => change.BotId).Should().Equal(bot.Id);
        stored.Should().Match<BotDetail>(found => !found.MemorySettings.Enabled
            && found.SandboxPolicy == "private" && found.SandboxSettings.Network == "off");
    }

    [Fact]
    public async Task Two_space_settings_saves_wait_for_the_same_row_and_preserve_both_changes()
    {
        var owner = await SeedPerson("owner");
        var defaultsClient = await SignIn(owner);
        var instructionsClient = await SignIn(owner);
        var strict = Plain() with { MemoryChangeable = false };

        await using var spaceRow = await HoldSpaceRow(owner);
        var savingDefaults = defaultsClient.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(strict));
        await WaitForBlockedBy(spaceRow.BackendPid);
        var savingInstructions = instructionsClient.Put(
            $"{Space(owner.SpaceId)}/instructions",
            new SetSpaceInstructionsRequest(null, "Keep replies concise."));
        await WaitForLockWaiters(2);

        await spaceRow.Release();
        await ReadAs<SpaceBotDefaultsResponse>(await savingDefaults, HttpStatusCode.OK);
        await ReadAs<SpaceInstructionsResponse>(await savingInstructions, HttpStatusCode.OK);
        var defaults = await GetFor<SpaceBotDefaultsResponse>(defaultsClient, Defaults(owner.SpaceId));
        var instructions = await GetFor<SpaceInstructionsResponse>(
            instructionsClient,
            $"{Space(owner.SpaceId)}/instructions");

        defaults.Defaults.MemoryChangeable.Should().BeFalse(
            "the instruction save must preserve the lock saved just before it");
        instructions.DefaultStyle.Should().Be("Keep replies concise.");
    }

    [Fact]
    public async Task One_bot_that_cannot_be_changed_stops_the_whole_save_or_apply_and_names_itself()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var alpha = await CreateBot(client, owner.SpaceId, "Alpha");
        var zed = await CreateBot(client, owner.SpaceId, "Zed");
        var memoryOn = Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null) };
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition", memoryOn);
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{zed.Id}/definition", memoryOn);
        await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            (await db.Bots.SingleAsync(found => found.Id == zed.Id, Token)).Instructions = new string('x', BotService.MaxInstructionsLength + 1);
            await db.SaveChangesAsync(Token);
            return true;
        });
        var locked = Plain() with { MemoryChangeable = false };
        var expected = $"Zed could not be changed: Keep the instructions under {BotService.MaxInstructionsLength} characters. Fix that in Zed's editor, then try again. No bot was changed.";

        var preview = await PostOk<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/preview", locked);
        var save = await client.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked, preview.Fingerprint));
        var afterSave = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");
        var stored = await GetFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId));
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain()));
        var list = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");
        var apply = await client.Post($"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("memory", list.Fingerprint));
        var afterApply = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");

        preview.Changes.Select(change => change.BotName).Should().Equal("Alpha", "Zed");
        save.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(save)).Should().Be(expected);
        afterSave.MemorySettings.Enabled.Should().BeTrue("Alpha, changed before Zed refused, is rolled back");
        stored.Defaults.MemoryChangeable.Should().BeTrue("the defaults are not saved either");
        list.Changes.Select(change => change.BotName).Should().Equal("Alpha", "Zed");
        apply.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(apply)).Should().Be(expected);
        afterApply.MemorySettings.Enabled.Should().BeTrue();
    }

    [Fact]
    public async Task Another_space_cannot_list_save_or_apply_these_defaults_and_its_bots_are_never_listed()
    {
        var owner = await SeedPerson("owner");
        var stranger = await SeedPerson("stranger");
        var client = await SignIn(owner);
        var outsider = await SignIn(stranger);
        var mine = await CreateBot(client, owner.SpaceId, "Mine");
        var theirs = await CreateBot(outsider, stranger.SpaceId, "Theirs");
        var memoryOn = Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null) };
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{mine.Id}/definition", memoryOn);
        await PutFor<BotDetail>(outsider, $"{Space(stranger.SpaceId)}/bots/{theirs.Id}/definition", memoryOn);
        var locked = Plain() with { MemoryChangeable = false };

        var preview = await PostOk<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/preview", locked);
        var previewElsewhere = await outsider.Post($"{Defaults(owner.SpaceId)}/preview", locked);
        var saveElsewhere = await outsider.Put(Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked, preview.Fingerprint));
        var listElsewhere = await outsider.Get($"{Defaults(owner.SpaceId)}/apply/memory");
        var applyElsewhere = await outsider.Post($"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("memory", "x"));
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(locked, preview.Fingerprint));
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true }));
        var apply = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");
        var theirsAfter = await GetFor<BotDetail>(outsider, $"{Space(stranger.SpaceId)}/bots/{theirs.Id}/definition");

        preview.Changes.Select(change => change.BotId).Should().Equal(mine.Id);
        previewElsewhere.StatusCode.Should().Be(HttpStatusCode.NotFound);
        saveElsewhere.StatusCode.Should().Be(HttpStatusCode.NotFound);
        listElsewhere.StatusCode.Should().Be(HttpStatusCode.NotFound);
        applyElsewhere.StatusCode.Should().Be(HttpStatusCode.NotFound);
        apply.Changes.Select(change => change.BotId).Should().Equal(mine.Id);
        theirsAfter.MemorySettings.Enabled.Should().BeTrue("a lock in one space never changes a bot of another");
    }

    #endregion

    #region Apply To All Bots

    [Fact]
    public async Task Apply_to_all_bots_lists_what_will_change_and_changes_exactly_that()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var alpha = await CreateBot(client, owner.SpaceId, "Alpha");
        var beta = await CreateBot(client, owner.SpaceId, "Beta");
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{beta.Id}/definition", Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null), RunLimits = new RunLimitsBody(9, null, null) });
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true, MaxSteps = 9 }));

        var memory = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");
        var applied = await PostOk<IReadOnlyList<BotDefaultsChange>>(client, $"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("memory", memory.Fingerprint));
        var alphaAfter = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");
        var again = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");

        memory.Changes.Should().Equal(new BotDefaultsChange(alpha.Id, "Alpha", "Remembers nothing", "Remembers people"));
        applied.Should().Equal(memory.Changes);
        alphaAfter.MemorySettings.Enabled.Should().BeTrue();
        alphaAfter.RunLimits.MaxSteps.Should().BeNull("applying the memory default changes nothing else");
        again.Changes.Should().BeEmpty();

        var rows = await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var audit = services.GetRequiredService<AuditRepository>();
            return (await audit.ListEntriesAbout(owner.SpaceId, Token)).Concat(await audit.ListEntriesAbout(alpha.Id, Token)).ToList();
        });
        rows.Should().ContainSingle(row => row.Action == BotDefaultsService.AppliedAction && row.ActorId == owner.UserId)
            .Which.Data.GetRawText().Should().Contain(alpha.Id.ToString());
        rows.Where(row => row.Action == "bot.updated").Should().ContainSingle("the one bot changed records its change");
    }

    [Fact]
    public async Task A_list_that_no_longer_matches_the_bots_changes_nothing_and_returns_the_list_as_it_is_now()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var alpha = await CreateBot(client, owner.SpaceId, "Alpha");
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { MaxSteps = 4 }));
        var seen = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/limits");
        var beta = await CreateBot(client, owner.SpaceId, "Beta");
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{beta.Id}/definition", Nothing() with { RunLimits = new RunLimitsBody(30, null, null) });

        var stale = await client.Post($"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("limits", seen.Fingerprint));
        var now = (await stale.Content.ReadFromJsonAsync<BotDefaultsPreview>(Token))!;
        var alphaAfter = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");

        seen.Changes.Select(change => change.BotId).Should().Equal(alpha.Id);
        stale.StatusCode.Should().Be(HttpStatusCode.Conflict);
        now.Changes.Select(change => change.BotName).Should().BeEquivalentTo(["Alpha", "Beta"]);
        now.Changes.Single(change => change.BotName == "Beta").Should().Match<BotDefaultsChange>(change => change.Now == "30 model calls" && change.After == "4 model calls");
        alphaAfter.RunLimits.MaxSteps.Should().BeNull("nothing changes when the list was not the one the person saw");
    }

    [Fact]
    public async Task Applying_a_default_every_bot_already_has_changes_nothing_and_writes_no_audit_row()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        await CreateBot(client, owner.SpaceId, "Alpha");

        var list = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");
        var applied = await PostOk<IReadOnlyList<BotDefaultsChange>>(client, $"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("memory", list.Fingerprint));
        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(owner.SpaceId, Token));

        list.Changes.Should().BeEmpty();
        applied.Should().BeEmpty();
        rows.Should().NotContain(row => row.Action == BotDefaultsService.AppliedAction);
    }

    #endregion

    #region Narrowing

    [Fact]
    public async Task A_bot_may_tighten_a_default_and_may_loosen_it_only_where_the_space_lets_it()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { SandboxPolicy = "private", MemoryChangeable = false, SandboxChangeable = false }));

        var memoryOn = await client.Put(route, Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null) });
        var shared = await client.Put(route, Nothing() with { SandboxPolicy = "subtree" });
        var open = await client.Put(route, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("open", [], null) });
        var screen = await client.Put(route, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null, Desktop: true) });
        var stricter = await PutFor<BotDetail>(client, route, Nothing() with { SandboxPolicy = "none" });
        var renamed = await PutFor<BotDetail>(client, route, Nothing() with { Name = "Renamed" });

        memoryOn.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(memoryOn)).Should().Be(new BotDefaults { MemoryChangeable = false }.FindLooserMemory(true));
        shared.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        open.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        screen.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        stricter.SandboxPolicy.Should().Be("none");
        renamed.Name.Should().Be("Renamed");

        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { SandboxPolicy = "private" }));
        var nowShared = await PutFor<BotDetail>(client, route, Nothing() with { SandboxPolicy = "subtree", MemorySettings = new MemorySettingsBody(true, "summarization", null, null) });
        nowShared.SandboxPolicy.Should().Be("subtree", "a changeable default may be loosened");
        nowShared.MemorySettings.Enabled.Should().BeTrue();
    }

    [Fact]
    public async Task A_limit_the_space_does_not_let_bots_change_is_a_ceiling_for_every_bot()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), new SetBotDefaultsRequest(Plain() with { MaxSteps = 10, LimitsChangeable = false }));

        var higher = await client.Put(route, Nothing() with { RunLimits = new RunLimitsBody(11, null, null) });
        var lower = await PutFor<BotDetail>(client, route, Nothing() with { RunLimits = new RunLimitsBody(3, null, null) });

        higher.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(higher)).Should().Contain("from 1 to 10");
        lower.RunLimits.MaxSteps.Should().Be(3);
    }

    #endregion

    #region Roles And Audit

    [Fact]
    public async Task A_member_reads_the_defaults_and_cannot_change_or_apply_them_while_an_admin_can()
    {
        var owner = await SeedPerson("owner");
        var admin = await SeedMember(owner.SpaceId, "admin", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var route = Defaults(owner.SpaceId);

        var first = await GetFor<SpaceBotDefaultsResponse>(asMember, route);
        var denied = await asMember.Put(route, new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true }));
        var listDenied = await asMember.Get($"{route}/apply/memory");
        var applyDenied = await asMember.Post($"{route}/apply", new ApplyBotDefaultsRequest("memory", "x"));
        var saved = await PutFor<SpaceBotDefaultsResponse>(asAdmin, route, new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true }));
        var unknown = await asAdmin.Get($"{route}/apply/everything");

        first.Defaults.Should().Be(Plain() with { SandboxPolicy = "none" });
        denied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        listDenied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        applyDenied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        saved.Defaults.MemoryEnabled.Should().BeTrue();
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Every_change_to_a_default_is_in_the_audit_log_and_a_save_that_changes_nothing_is_not()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = Defaults(owner.SpaceId);

        await PutFor<SpaceBotDefaultsResponse>(client, route, new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true }));
        await PutFor<SpaceBotDefaultsResponse>(client, route, new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true }));
        await PutFor<SpaceBotDefaultsResponse>(client, route, new SetBotDefaultsRequest(Plain() with { MemoryEnabled = true, MaxTokens = 20_000 }));

        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(owner.SpaceId, Token));
        var changes = rows.Where(row => row.Action == BotDefaultsService.ChangedAction).ToList();

        changes.Should().HaveCount(2);
        changes.Should().OnlyContain(row => row.TargetKind == AuditTargets.Space && row.ActorId == owner.UserId);
        changes.Select(row => row.Data.GetRawText()).Should().Contain(raw => raw.Contains("memory_enabled")).And.Contain(raw => raw.Contains("max_tokens") && raw.Contains("20000"));
    }

    #endregion

    #region Private Methods

    private static BotDefaultsBody Plain() => new(null, null, false, true, null, "none", "off", false, true, null, null, null, true);

    private static UpdateBotRequest Nothing() => new(null, null, null, null, null, null, null, null, null, null, null, null, null);

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string Defaults(Guid spaceId) => $"{Space(spaceId)}/bot-defaults";

    private Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        SignIn(person.Email, person.Password);

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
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

    private Task<HeldTenantLock> HoldTree((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        HoldTenantLock(person, services => services.GetRequiredService<BotRepository>().LockTree(Token));

    private Task<HeldTenantLock> HoldBotRow(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Guid botId) =>
        HoldTenantLock(
            person,
            services => services.GetRequiredService<DroverDbContext>().Database.ExecuteSqlAsync(
                $"SELECT id FROM bots WHERE id = {botId} FOR UPDATE",
                Token));

    private Task<HeldTenantLock> HoldSpaceRow((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        HoldTenantLock(
            person,
            services => services.GetRequiredService<DroverDbContext>().Database.ExecuteSqlAsync(
                $"SELECT id FROM spaces WHERE id = {person.SpaceId} FOR UPDATE",
                Token));

    private async Task<HeldTenantLock> HoldTenantLock(
        (string Email, string Password, Guid UserId, Guid SpaceId) person,
        Func<IServiceProvider, Task> take)
    {
        var scope = Services.CreateAsyncScope();
        TenantWork? work = null;

        try
        {
            scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
            work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
            await take(scope.ServiceProvider);
            var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
            var backendPid = await db.Database.SqlQuery<int>($"SELECT pg_backend_pid() AS \"Value\"").SingleAsync(Token);
            return new(scope, work, backendPid);
        }
        catch
        {
            if (work is not null)
            {
                await work.DisposeAsync();
            }

            await scope.DisposeAsync();
            throw;
        }
    }

    private async Task WaitForBlockedBy(int backendPid)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE @blocker = ANY(pg_blocking_pids(pid)))",
            connection);
        command.Parameters.AddWithValue("blocker", backendPid);

        for (var attempt = 0; attempt < 300; attempt++)
        {
            if (await command.ExecuteScalarAsync(Token) is true)
            {
                return;
            }

            await Task.Delay(50, Token);
        }

        throw new TimeoutException($"No database writer waited for backend {backendPid}.");
    }

    private async Task WaitForLockWaiters(long count)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'",
            connection);

        for (var attempt = 0; attempt < 300; attempt++)
        {
            if ((long)(await command.ExecuteScalarAsync(Token))! >= count)
            {
                return;
            }

            await Task.Delay(50, Token);
        }

        throw new TimeoutException($"Fewer than {count} database writers waited for locks.");
    }

    private Task<bool> SeedCatalogEntry(Guid spaceId, Guid userId, Guid connectionId, string modelId, ModelCapabilities capabilities) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelCatalog.Add(new ModelCatalogEntry { ModelConnectionId = connectionId, Model = modelId, DisplayName = "Plain", Capabilities = capabilities, LastSeenAt = Time.GetUtcNow() });
            await db.SaveChangesAsync(Token);
            return true;
        });

    private static async Task<Guid> AddConnection(ApiClient client, Guid spaceId, string name) =>
        (await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, name, null, null, "scripted"))).Id;

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId, string name)
    {
        var connections = await GetFor<List<ModelConnectionSummary>>(client, $"{Space(spaceId)}/model-connections");
        var connection = connections.FirstOrDefault()?.Id ?? await AddConnection(client, spaceId, "Scripted");
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection, null));
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.Created);

    private static async Task<T> PostOk<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.OK);

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Put(path, body), HttpStatusCode.OK);

    private static async Task<T> GetFor<T>(ApiClient client, string path) =>
        await ReadAs<T>(await client.Get(path), HttpStatusCode.OK);

    private static async Task<T> ReadAs<T>(HttpResponseMessage response, HttpStatusCode expected)
    {
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private sealed class HeldTenantLock(AsyncServiceScope scope, TenantWork work, int backendPid) : IAsyncDisposable
    {
        #region Private Fields

        private bool released;

        #endregion

        #region Properties

        public int BackendPid { get; } = backendPid;

        #endregion

        #region Public Methods

        public async Task Release()
        {
            if (released)
            {
                return;
            }

            released = true;
            await work.DisposeAsync();
            await scope.DisposeAsync();
        }

        #endregion

        #region Interface Implementations

        public ValueTask DisposeAsync() => new(Release());

        #endregion
    }

    #endregion
}
