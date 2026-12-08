namespace Drover.Server.Tests;

/// <summary>
/// A schedule saved through the API comes due and is sent, over the in-process server and real PostgreSQL: its run
/// is an ordinary run, readable through the thread endpoints, and its message says it was sent by the schedule. Run once
/// now, it is an ordinary run of the person who asked.
/// </summary>
public sealed class ScheduleApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string Prompt = "Brief me on what changed overnight.";

    private const string Cron = "0 9 * * *";

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private readonly ScriptedModel script = new([new TextOutput("Nothing changed overnight.")]);

    private ScriptedModelProvider? model;

    private readonly LastRunQueries lastRunQueries = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));
        services.ConfigureDbContext<DroverDbContext>(options => options.AddInterceptors(lastRunQueries));
    }

    #endregion

    #region Firing

    [Fact]
    public async Task A_schedule_saved_through_the_api_fires_and_its_run_and_message_are_read_through_the_thread_endpoints()
    {
        var (email, password, userId, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(client, spaceId);
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var saved = await PostFor<BotScheduleResponse>(client, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);

        await MakeDue(spaceId, userId, saved.Id);
        await Services.GetRequiredService<ScheduleRunner>().SendDue(Token);
        var thread = (await GetFor<List<ThreadSummary>>(client, $"{Space(spaceId)}/bots/{botId}/threads")).Should().ContainSingle().Which;
        var run = await WaitForCompleted(client, spaceId, (await LastOf(client, schedules)).LastRunId!.Value);
        var messages = await GetFor<List<MessageResponse>>(client, $"{Space(spaceId)}/threads/{thread.Id}/messages");
        var after = await LastOf(client, schedules);
        var page = await GetFor<SchedulePage>(client, $"{Space(spaceId)}/schedules/page");

        page.Schedules.Should().ContainSingle().Which.Should().Be(after, "the page includes visible last-run details");
        page.Next.Should().BeNull();
        thread.IsMain.Should().BeTrue("ordinary schedules use the main conversation");
        run.ThreadId.Should().Be(thread.Id);
        messages.Select(message => message.Role).Should().Equal("user", "assistant");
        messages[0].Should().Match<MessageResponse>(sent => sent.ScheduleId == saved.Id && sent.ScheduleCron == Cron && sent.Parts[0].Text == Prompt);
        messages[1].ScheduleId.Should().BeNull("the bot's reply is the bot's own");
        after.Should().Match<BotScheduleResponse>(schedule =>
            schedule.LastRunId == run.Id && schedule.LastOutcome == "completed" && schedule.LastRunAt != null && schedule.NextRunAt == saved.NextRunAt);
        var stored = await ReadRun(spaceId, userId, run.Id);
        stored.Trigger.Should().Be(RunTrigger.Schedule);
        stored.PrincipalUserId.Should().Be(userId);
    }

    #endregion

    #region Running Once

    [Fact]
    public async Task Running_a_schedule_once_is_for_owners_and_admins_runs_as_the_one_who_asked_and_leaves_its_next_time()
    {
        var (email, password, aliceId, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(alice, spaceId);
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var saved = await PostFor<BotScheduleResponse>(alice, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);
        var (bobEmail, bobPassword, bobId) = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var bob = NewClient();
        (await bob.SignIn(bobEmail, bobPassword)).EnsureSuccessStatusCode();
        var (carolEmail, carolPassword, _) = await SeedMember(spaceId, "carol", MembershipRole.Member);
        var carol = NewClient();
        (await carol.SignIn(carolEmail, carolPassword)).EnsureSuccessStatusCode();

        var byMember = await carol.Post($"{schedules}/{saved.Id}/run-once", null);
        var unknown = await bob.Post($"{schedules}/{Guid.CreateVersion7()}/run-once", null);
        var started = await PostFor<ScheduleRunOnceResponse>(bob, $"{schedules}/{saved.Id}/run-once", null, HttpStatusCode.Accepted);
        var run = await WaitForCompleted(bob, spaceId, started.RunId!.Value);
        var bobsThreads = await GetFor<List<ThreadSummary>>(bob, $"{Space(spaceId)}/bots/{botId}/threads");
        var alicesThreads = await GetFor<List<ThreadSummary>>(alice, $"{Space(spaceId)}/bots/{botId}/threads");
        var messages = await GetFor<List<MessageResponse>>(bob, $"{Space(spaceId)}/threads/{started.ThreadId}/messages");
        var after = await LastOf(alice, schedules);

        byMember.StatusCode.Should().Be(HttpStatusCode.Forbidden, "a member reads routines and does not run them");
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        run.ThreadId.Should().Be(started.ThreadId);
        bobsThreads.Should().ContainSingle(thread => thread.Id == started.ThreadId);
        alicesThreads.Should().NotContain(thread => thread.Id == started.ThreadId, "the conversation is bob's own");
        messages[0].Should().Match<MessageResponse>(sent => sent.ScheduleId == saved.Id && sent.Parts[0].Text == Prompt);
        var stored = await ReadRun(spaceId, bobId, run.Id);
        stored.PrincipalUserId.Should().Be(bobId, "a run started by hand acts for the person who started it, never the schedule's owner");
        stored.PrincipalUserId.Should().NotBe(aliceId);
        after.Should().Match<BotScheduleResponse>(schedule =>
            schedule.NextRunAt == saved.NextRunAt && schedule.LastRunId == null && schedule.LastRunAt == null && schedule.LastOutcome == null);
    }

    [Fact]
    public async Task Running_a_schedule_of_a_paused_bot_once_says_why_in_a_sentence()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(client, spaceId);
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var saved = await PostFor<BotScheduleResponse>(client, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);
        (await client.Post($"{Space(spaceId)}/bots/{botId}/pause", null)).EnsureSuccessStatusCode();

        var refused = await client.Post($"{schedules}/{saved.Id}/run-once", null);

        refused.StatusCode.Should().Be(HttpStatusCode.Conflict);
        (await refused.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Be("Briefer is paused, so its routines do not run. Resume it first.");
    }

    [Fact]
    public async Task A_time_is_checked_before_it_is_saved_with_the_servers_sentence_or_its_next_times()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(client, spaceId);
        var check = $"{Space(spaceId)}/bots/{botId}/schedules/check";

        var valid = await PostFor<ScheduleCheckResponse>(client, check, new ScheduleCheckBody("*/20 9-17 * * 1-5", "Europe/Berlin"), HttpStatusCode.OK);
        var invalid = await PostFor<ScheduleCheckResponse>(client, check, new ScheduleCheckBody("61 8 * * *", "UTC"), HttpStatusCode.OK);
        var badZone = await PostFor<ScheduleCheckResponse>(client, check, new ScheduleCheckBody("0 8 * * *", "Mars/Olympus"), HttpStatusCode.OK);
        var neverComes = await PostFor<ScheduleCheckResponse>(client, check, new ScheduleCheckBody("0 0 30 2 *", "UTC"), HttpStatusCode.OK);
        var leapDay = await PostFor<ScheduleCheckResponse>(client, check, new ScheduleCheckBody("0 0 29 2 *", "UTC"), HttpStatusCode.OK);
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var refusedOnCreate = await client.Post(schedules, new BotScheduleBody("0 0 30 2 *", "UTC", Prompt, "new_thread", true));
        var saved = await PostFor<BotScheduleResponse>(client, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);
        var refusedOnUpdate = await client.Put($"{schedules}/{saved.Id}", new BotScheduleBody("0 0 31 4 *", "UTC", Prompt, "new_thread", true));

        valid.Problem.Should().BeNull();
        valid.Next.Should().HaveCount(3).And.BeInAscendingOrder();
        valid.Next.Should().OnlyContain(time => time > Time.GetUtcNow() && time.Minute % 20 == 0);
        invalid.Problem.Should().StartWith("Write the time as five cron fields");
        invalid.Next.Should().BeEmpty();
        badZone.Problem.Should().StartWith("Choose a time zone by its IANA name");
        const string NeverComes = "That time never comes: no date matches it. For example, 0 0 30 2 * asks for 30 February.";
        neverComes.Should().Match<ScheduleCheckResponse>(result => result.Problem == NeverComes && result.Next.Count == 0);
        leapDay.Problem.Should().BeNull();
        leapDay.Next.Should().HaveCount(3).And.BeInAscendingOrder();
        leapDay.Next.Should().OnlyContain(time => time.Month == 2 && time.Day == 29, "each of the three times is a 29 February");
        foreach (var refused in new[] { refusedOnCreate, refusedOnUpdate })
        {
            refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await refused.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Be(NeverComes);
        }

        (await GetFor<List<BotScheduleResponse>>(client, schedules)).Should().ContainSingle("only the schedule with a time that comes was saved")
            .Which.Cron.Should().Be(Cron, "the refused update changed nothing");
    }

    #endregion

    #region My Routines

    [Fact]
    public async Task A_member_lists_and_turns_off_the_routines_that_run_as_them()
    {
        var (alice, spaceId, botId, bob, bobId) = await SpaceWithADemotedAdmin();
        var otherBotId = await CreateBot(alice, spaceId);
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var alicesOwn = await PostFor<BotScheduleResponse>(alice, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);
        var removedBotId = await CreateBot(alice, spaceId);
        var (first, second, onRemovedBot) = (await BobsRoutine(spaceId, bobId, botId), await BobsRoutine(spaceId, bobId, otherBotId), await BobsRoutine(spaceId, bobId, removedBotId));
        (await alice.Delete($"{Space(spaceId)}/bots/{removedBotId}")).EnsureSuccessStatusCode();

        var listed = await GetFor<List<BotScheduleResponse>>(bob, $"{Space(spaceId)}/schedules/mine");
        var turnedOff = await PostFor<BotScheduleResponse>(bob, $"{Space(spaceId)}/schedules/mine/{first}/turn-off", null, HttpStatusCode.OK);
        var onRemovedBotTurnedOff = await bob.Post($"{Space(spaceId)}/schedules/mine/{onRemovedBot}/turn-off", null);
        var afterwards = await GetFor<List<BotScheduleResponse>>(bob, $"{Space(spaceId)}/schedules/mine");
        var audit = await InSpace(spaceId, bobId, db => db.AuditLog.AsNoTracking()
            .Where(entry => entry.Action == "bot.schedule_changed").ToListAsync(Token));

        listed.Select(schedule => schedule.Id).Should().BeEquivalentTo([first, second], "only bob's routines, and none on a removed bot");
        listed.Should().NotContain(schedule => schedule.Id == alicesOwn.Id || schedule.Id == onRemovedBot);
        turnedOff.Should().Match<BotScheduleResponse>(schedule => schedule.Id == first && !schedule.Enabled && schedule.NextRunAt == null);
        onRemovedBotTurnedOff.StatusCode.Should().Be(HttpStatusCode.NotFound, "a removed bot's routine is not one of theirs to see");
        afterwards.Single(schedule => schedule.Id == first).Enabled.Should().BeFalse();
        afterwards.Single(schedule => schedule.Id == second).Enabled.Should().BeTrue();
        audit.Should().ContainSingle().Which.Should().Match<AuditLogEntry>(entry => entry.ActorId == bobId && entry.TargetId == botId);
    }

    [Fact]
    public async Task A_member_cannot_touch_another_persons_routine_through_the_mine_routes()
    {
        var (alice, spaceId, botId, bob, bobId) = await SpaceWithADemotedAdmin();
        var schedules = $"{Space(spaceId)}/bots/{botId}/schedules";
        var alicesOwn = await PostFor<BotScheduleResponse>(alice, schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true), HttpStatusCode.Created);
        var bobsOwn = await BobsRoutine(spaceId, bobId, botId);
        (await bob.Post($"{Space(spaceId)}/schedules/mine/{bobsOwn}/turn-off", null)).EnsureSuccessStatusCode();

        var someoneElses = await bob.Post($"{Space(spaceId)}/schedules/mine/{alicesOwn.Id}/turn-off", null);
        var unknown = await bob.Post($"{Space(spaceId)}/schedules/mine/{Guid.CreateVersion7()}/turn-off", null);
        var removing = await bob.Delete($"{Space(spaceId)}/schedules/mine/{bobsOwn}");
        var turningOn = await bob.Put($"{Space(spaceId)}/schedules/mine/{bobsOwn}", new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true));
        (await bob.Get(schedules)).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await bob.Post(schedules, new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true)))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await bob.Put($"{schedules}/{bobsOwn}", new BotScheduleBody(Cron, "UTC", Prompt, "new_thread", true)))
            .StatusCode.Should().Be(HttpStatusCode.NotFound);
        List<HttpResponseMessage> botRoutes =
        [
            await bob.Post($"{schedules}/check", new ScheduleCheckBody(Cron, "UTC")),
            await bob.Delete($"{schedules}/{bobsOwn}"),
            await bob.Post($"{schedules}/{bobsOwn}/run-once", null),
        ];

        someoneElses.StatusCode.Should().Be(HttpStatusCode.NotFound, "a member does not learn that someone else's routine exists");
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        removing.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.MethodNotAllowed);
        turningOn.StatusCode.Should().BeOneOf(HttpStatusCode.NotFound, HttpStatusCode.MethodNotAllowed);
        botRoutes.Should().OnlyContain(response => response.StatusCode == HttpStatusCode.Forbidden, "the bot's routines stay with owners and admins");
        var stored = await InSpace(spaceId, bobId, db => db.BotSchedules.AsNoTracking().OrderBy(schedule => schedule.Id).ToListAsync(Token));
        stored.Should().HaveCount(2, "nothing was added or removed");
        stored.Single(schedule => schedule.Id == alicesOwn.Id).Should().Match<BotSchedule>(schedule => schedule.Enabled && schedule.NextRunAt != null);
        stored.Single(schedule => schedule.Id == bobsOwn).Enabled.Should().BeFalse("nothing turned it back on");
    }

    [Fact]
    public async Task Another_space_gets_not_found_on_the_mine_routes()
    {
        var (_, spaceId, botId, _, bobId) = await SpaceWithADemotedAdmin();
        var bobsOwn = await BobsRoutine(spaceId, bobId, botId);
        var (strangerEmail, strangerPassword, _, strangerSpaceId) = await SeedPerson("stranger");
        var stranger = NewClient();
        (await stranger.SignIn(strangerEmail, strangerPassword)).EnsureSuccessStatusCode();

        var list = await stranger.Get($"{Space(spaceId)}/schedules/mine");
        var turnOff = await stranger.Post($"{Space(spaceId)}/schedules/mine/{bobsOwn}/turn-off", null);
        var turnOffFromOwnSpace = await stranger.Post($"{Space(strangerSpaceId)}/schedules/mine/{bobsOwn}/turn-off", null);
        var ownList = await GetFor<List<BotScheduleResponse>>(stranger, $"{Space(strangerSpaceId)}/schedules/mine");

        new[] { list, turnOff, turnOffFromOwnSpace }.Should().OnlyContain(response => response.StatusCode == HttpStatusCode.NotFound);
        ownList.Should().BeEmpty();
        (await InSpace(spaceId, bobId, db => db.BotSchedules.AsNoTracking().SingleAsync(schedule => schedule.Id == bobsOwn, Token)))
            .Enabled.Should().BeTrue();
    }

    #endregion

    #region Space List

    [Fact]
    public async Task The_space_page_reads_only_its_prompts_and_last_run_ids_even_when_routines_change()
    {
        var (email, password, userId, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(client, spaceId);
        var now = Time.GetUtcNow();
        var routines = Enumerable.Range(1, 91).Select(number => new BotSchedule
        {
            Id = Guid.Parse($"0196f1a0-0000-7000-8000-{number:000000000000}"),
            LastRunId = Guid.Parse($"0196f1a0-0000-7000-8001-{number:000000000000}"),
            SpaceId = spaceId,
            BotId = botId,
            OwnerUserId = userId,
            Cron = Cron,
            TimeZone = "UTC",
            Prompt = $"Sample routine {number}",
            Enabled = number <= 61,
            NextRunAt = number <= 31 ? now.AddHours(32 - number) : null,
        }).ToArray();
        await InSpace(spaceId, userId, async db =>
        {
            db.BotSchedules.AddRange(routines.Reverse());
            return await db.SaveChangesAsync(Token);
        });

        var path = $"{Space(spaceId)}/schedules/page";
        Guid? next = null;
        int[] offsets = [0, 30, 60, 90];
        foreach (var offset in offsets)
        {
            var beforeLookup = lastRunQueries.Ids.Count;
            var address = next is { } after ? $"{path}?after={after}" : path;
            var page = await GetFor<SchedulePage>(client, address);
            var expected = routines.Skip(offset).Take(30).ToArray();

            page.Schedules.Select(row => row.Id).Should().Equal(expected.Select(routine => routine.Id));
            page.Schedules.Select(row => row.Prompt).Should().Equal(expected.Select(routine => routine.Prompt));
            var lookup = lastRunQueries.Ids.Skip(beforeLookup).Should().ContainSingle().Which;
            lookup.Should().BeEquivalentTo(expected.Select(routine => routine.LastRunId!.Value));
            next = page.Next;
            next.Should().Be(offset < 90 ? expected[^1].Id : null);

            if (offset is 0)
            {
                await InSpace(spaceId, userId, db => db.BotSchedules
                    .Where(schedule => schedule.Id == routines[0].Id || schedule.Id == routines[30].Id)
                    .ExecuteUpdateAsync(set => set
                        .SetProperty(schedule => schedule.Enabled, false)
                        .SetProperty(schedule => schedule.NextRunAt, (DateTimeOffset?)null), Token));
            }
        }

        var legacy = await GetFor<List<BotScheduleResponse>>(client, $"{Space(spaceId)}/schedules");
        legacy.Should().HaveCount(routines.Length);
    }


    [Fact]
    public async Task The_space_list_returns_every_live_bots_schedules_in_order()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var (firstBotId, secondBotId) = (await CreateBot(alice, spaceId), await CreateBot(alice, spaceId));

        // The one that is off is made first and the later times come first, so neither the order made nor the id gives the order asked for.
        var off = await Routine(alice, spaceId, firstBotId, "0 6 * * *", enabled: false);
        var late = await Routine(alice, spaceId, firstBotId, "0 21 * * *", enabled: true);
        var early = await Routine(alice, spaceId, secondBotId, "30 4 * * *", enabled: true);
        var middle = await Routine(alice, spaceId, secondBotId, "0 13 * * *", enabled: true);

        var listed = await GetFor<List<BotScheduleResponse>>(alice, $"{Space(spaceId)}/schedules");

        listed.Select(schedule => schedule.Id).Should().BeEquivalentTo([off.Id, late.Id, early.Id, middle.Id]);
        listed.Select(schedule => schedule.Enabled).Should().Equal(true, true, true, false);
        listed.Take(3).Select(schedule => schedule.NextRunAt!.Value).Should().BeInAscendingOrder();
        listed[^1].Should().Match<BotScheduleResponse>(schedule => schedule.Id == off.Id && schedule.NextRunAt == null && schedule.BotId == firstBotId);
        listed.Select(schedule => schedule.BotId).Distinct().Should().BeEquivalentTo([firstBotId, secondBotId]);
    }

    [Theory]
    [InlineData("")]
    [InlineData("/page")]
    public async Task A_member_cannot_list_the_spaces_schedules(string suffix)
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var (memberEmail, memberPassword, _) = await SeedMember(spaceId, "bob", MembershipRole.Member);
        var member = NewClient();
        (await member.SignIn(memberEmail, memberPassword)).EnsureSuccessStatusCode();
        var (strangerEmail, strangerPassword, _, _) = await SeedPerson("stranger");
        var stranger = NewClient();
        (await stranger.SignIn(strangerEmail, strangerPassword)).EnsureSuccessStatusCode();
        var route = $"{Space(spaceId)}/schedules{suffix}";

        var byMember = await member.Get(route);
        var byStranger = await stranger.Get(route);
        var signedOut = await NewClient().Get(route);
        var noSuchSpace = await alice.Get($"{Space(Guid.CreateVersion7())}/schedules{suffix}");

        byMember.StatusCode.Should().Be(HttpStatusCode.Forbidden, "a member lists their own routines, not the space's");
        byStranger.StatusCode.Should().Be(HttpStatusCode.NotFound, "a space the caller is not in does not show that it exists");
        signedOut.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        noSuchSpace.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Another_spaces_schedules_are_not_listed()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var (otherEmail, otherPassword, _, otherSpaceId) = await SeedPerson("stranger");
        var other = NewClient();
        (await other.SignIn(otherEmail, otherPassword)).EnsureSuccessStatusCode();
        var mine = await Routine(alice, spaceId, await CreateBot(alice, spaceId), Cron, enabled: true);
        var theirs = await Routine(other, otherSpaceId, await CreateBot(other, otherSpaceId), "0 10 * * *", enabled: true);

        var aliceSees = await GetFor<List<BotScheduleResponse>>(alice, $"{Space(spaceId)}/schedules");
        var otherSees = await GetFor<List<BotScheduleResponse>>(other, $"{Space(otherSpaceId)}/schedules");

        aliceSees.Select(schedule => schedule.Id).Should().Equal(mine.Id);
        otherSees.Select(schedule => schedule.Id).Should().Equal(theirs.Id);
    }

    [Fact]
    public async Task A_removed_bots_schedules_are_not_listed()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var (keptBotId, removedBotId) = (await CreateBot(alice, spaceId), await CreateBot(alice, spaceId));
        var kept = await Routine(alice, spaceId, keptBotId, Cron, enabled: true);
        await Routine(alice, spaceId, removedBotId, "0 10 * * *", enabled: true);
        (await alice.Delete($"{Space(spaceId)}/bots/{removedBotId}")).EnsureSuccessStatusCode();

        var listed = await GetFor<List<BotScheduleResponse>>(alice, $"{Space(spaceId)}/schedules");

        listed.Select(schedule => schedule.Id).Should().Equal(kept.Id);
    }

    #endregion

    #region Time Zones

    [Fact]
    public async Task Every_listed_time_zone_passes_the_schedule_check()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(alice, spaceId);

        var zones = await GetFor<List<TimeZoneChoice>>(alice, "/api/time-zones");

        zones.Should().NotBeEmpty();
        zones.Select(zone => zone.Id).Should().Contain("Europe/Berlin").And.BeInAscendingOrder(StringComparer.Ordinal).And.OnlyHaveUniqueItems();
        zones.Single(zone => zone.Id == "Europe/Berlin").OffsetMinutes.Should().BeOneOf(60, 120);
        var refused = new List<string>();

        foreach (var zone in zones)
        {
            var check = await PostFor<ScheduleCheckResponse>(alice, $"{Space(spaceId)}/bots/{botId}/schedules/check", new ScheduleCheckBody(Cron, zone.Id), HttpStatusCode.OK);

            if (check.Problem is not null)
            {
                refused.Add($"{zone.Id}: {check.Problem}");
            }
        }

        refused.Should().BeEmpty("a zone the list offers must be one the server accepts");
    }

    [Fact]
    public async Task Time_zones_need_a_signed_in_person()
    {
        var signedOut = await NewClient().Get("/api/time-zones");

        signedOut.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// Alice owns a space with a bot; bob was an admin who made routines there and is now a member. Nothing changes a
    /// role yet, so the role is lowered in the database, as the change that adds it will.
    /// </summary>
    private async Task<(ApiClient Alice, Guid SpaceId, Guid BotId, ApiClient Bob, Guid BobId)> SpaceWithADemotedAdmin()
    {
        var (email, password, _, spaceId) = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(email, password)).EnsureSuccessStatusCode();
        var botId = await CreateBot(alice, spaceId);
        var (bobEmail, bobPassword, bobId) = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var bob = NewClient();
        (await bob.SignIn(bobEmail, bobPassword)).EnsureSuccessStatusCode();
        return (alice, spaceId, botId, bob, bobId);
    }

    /// <summary>A routine bob made while he was an admin, after which his role is lowered to member.</summary>
    private async Task<Guid> BobsRoutine(Guid spaceId, Guid bobId, Guid botId)
    {
        await SetRole(spaceId, bobId, MembershipRole.Admin);
        var change = await InSpaceAs<ScheduleService, ScheduleChange>(spaceId, bobId, schedules =>
            schedules.Create(botId, new ScheduleEdit(Cron, "UTC", Prompt, ScheduleThreadMode.NewThread, true), bobId, Token));
        change.Problem.Should().BeNull();
        await SetRole(spaceId, bobId, MembershipRole.Member);
        return change.Schedule!.Id;
    }

    private Task<int> SetRole(Guid spaceId, Guid userId, MembershipRole role) =>
        InSpace(spaceId, userId, db => db.Memberships
            .Where(membership => membership.UserId == userId)
            .ExecuteUpdateAsync(set => set.SetProperty(membership => membership.Role, role), Token));

    private async Task<TResult> InSpaceAs<TService, TResult>(Guid spaceId, Guid userId, Func<TService, Task<TResult>> work)
        where TService : notnull
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider.GetRequiredService<TService>());
        await transaction.Commit(Token);
        return result;
    }

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static async Task<Guid> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Briefer", "Brief me.", connection.Id, null), HttpStatusCode.Created);
        return bot.Id;
    }

    private static Task<BotScheduleResponse> Routine(ApiClient client, Guid spaceId, Guid botId, string cron, bool enabled) =>
        PostFor<BotScheduleResponse>(client, $"{Space(spaceId)}/bots/{botId}/schedules", new BotScheduleBody(cron, "UTC", Prompt, "new_thread", enabled), HttpStatusCode.Created);

    private static async Task<BotScheduleResponse> LastOf(ApiClient client, string schedules) =>
        (await GetFor<List<BotScheduleResponse>>(client, schedules)).Single();

    private static async Task<RunSummary> WaitForCompleted(ApiClient client, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (run.Status is "completed")
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"the scheduled run should complete; it is {run.Status}");
            await Task.Delay(50, Token);
        }
    }

    /// <summary>
    /// The time the schedule is due has passed: its next_run_at is put a minute behind the server's clock, as if the
    /// server had been waiting for it since it was saved. A day of the server's clock is not moved, so the session
    /// stays signed in.
    /// </summary>
    private Task<int> MakeDue(Guid spaceId, Guid userId, Guid scheduleId) =>
        InSpace(spaceId, userId, db => db.BotSchedules
            .Where(schedule => schedule.Id == scheduleId)
            .ExecuteUpdateAsync(set => set.SetProperty(schedule => schedule.NextRunAt, Time.GetUtcNow().AddMinutes(-1)), Token));

    /// <summary>The stored run, read as its own person in its space: the contract does not carry its trigger.</summary>
    private Task<Run> ReadRun(Guid spaceId, Guid userId, Guid runId) =>
        InSpace(spaceId, userId, db => db.Runs.AsNoTracking().SingleAsync(found => found.Id == runId, Token));

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<DroverDbContext, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider.GetRequiredService<DroverDbContext>());
        await transaction.Commit(Token);
        return result;
    }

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

    #region Nested Types

    private sealed class LastRunQueries : DbCommandInterceptor
    {
        #region Properties

        public ConcurrentQueue<Guid[]> Ids { get; } = new();

        #endregion

        #region Overrides

        public override ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(
            DbCommand command,
            CommandEventData eventData,
            InterceptionResult<DbDataReader> result,
            CancellationToken cancellationToken = default)
        {
            if (command.CommandText.Contains("FROM runs AS", StringComparison.Ordinal)
                && command.CommandText.Contains("JOIN threads AS", StringComparison.Ordinal))
            {
                foreach (var ids in command.Parameters.Cast<DbParameter>().Select(parameter => parameter.Value)
                    .OfType<Guid[]>())
                {
                    Ids.Enqueue(ids);
                }
            }

            return base.ReaderExecutingAsync(command, eventData, result, cancellationToken);
        }

        #endregion
    }

    #endregion
}
