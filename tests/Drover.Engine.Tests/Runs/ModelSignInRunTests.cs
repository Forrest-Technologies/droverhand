namespace Drover.Engine.Tests.Runs;

/// <summary>
/// Runs on a connection each person signs in to, end to end: a token that runs out while a run goes on is renewed
/// before the next model call; a routine acts with its owner's sign-in and a delegated run with its parent's person's;
/// a connection test and a refresh renew a token that runs out soon; and no token reaches the run's events or the log.
/// </summary>
public sealed class ModelSignInRunTests(PostgresServer postgres)
{
    #region Renewing During A Run

    [Fact]
    public async Task A_token_that_runs_out_while_a_run_goes_on_is_renewed_and_the_later_call_carries_the_new_one()
    {
        var tools = new TestTools().Add("test.lookup", ToolSensitivity.Read, """{"answer":42}""");
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new ToolCallOutput("c1", "test_lookup")], [new TextOutput("It is 42.")]), tools);
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind) { Lifetime = ModelCredentials.RefreshLead + TimeSpan.FromSeconds(3) };
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        var callsBefore = world.Model.KeysSeen.Count;

        // The first model call takes long enough that the token the run started with is within the lead after it.
        world.Model.BeforeCall = call => call == 0 ? Task.Delay(TimeSpan.FromSeconds(4), RunWorld.Token) : Task.CompletedTask;
        var threadId = await world.NewThread();
        var runId = await world.Post(threadId, "What is it?");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        List<string?> keys = [.. world.Model.KeysSeen.Skip(callsBefore)];
        keys.Should().HaveCount(2, "each model call is given its own credential");
        keys.Should().OnlyContain(key => key != null && signIn.Issued.Contains(key));
        keys[1].Should().NotBe(keys[0], "the later call carries the renewed token");
        signIn.Refreshes.Should().BeGreaterThanOrEqualTo(1);

        await host.Services.GetRequiredService<ModelSignIns>().SignOut(world.SpaceId, world.UserId, world.ConnectionId, RunWorld.Token);
        var events = JsonSerializer.Serialize(await world.ReadEvents(runId));
        var messages = JsonSerializer.Serialize(await world.ReadMessages(threadId));
        events.Should().NotContainAny(signIn.Issued, "no token reaches the run's events");
        messages.Should().NotContainAny(signIn.Issued);
        host.Log.Tail().Should().NotContainAny(signIn.Issued, "no token reaches the log, across sign-in, refresh, a run and sign-out");
        signIn.Revoked.Should().ContainSingle();
    }

    [Theory]
    [InlineData(401, false, 1, RunStatus.Completed)]
    [InlineData(401, true, 1, RunStatus.Failed)]
    [InlineData(400, false, 0, RunStatus.Failed)]
    [InlineData(403, false, 0, RunStatus.Failed)]
    public async Task An_unexpired_token_is_renewed_once_only_after_an_authentication_rejection(
        int providerStatus, bool rejectAgain, int refreshes, RunStatus expected)
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Hi.")]), new TestTools());
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind);
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        var attempts = 0;
        world.Model.BeforeCall = _ => Interlocked.Increment(ref attempts) == 1 || rejectAgain
            ? Task.FromException(ModelProviderException.FromStatus(providerStatus))
            : Task.CompletedTask;

        var run = await world.WaitForStatus(await world.Post(await world.NewThread(), "Hello?"), RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(expected, run.Error?.Message);
        attempts.Should().Be(1 + refreshes);
        signIn.Refreshes.Should().Be(refreshes);
        (await world.Read(db => db.ModelConnectionCredentials.SingleAsync(RunWorld.Token))).Status.Should().Be(ModelSignInStatus.Active);
    }

    [Fact]
    public async Task A_key_the_provider_refuses_ends_the_sign_in_and_the_next_run_is_told_to_sign_in_again_with_no_call()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Hi.")]), new TestTools());
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind) { NoEnd = true };
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        world.Model.BeforeCall = _ => Task.FromException(ModelProviderException.FromStatus(401));
        var firstRun = await world.Post(await world.NewThread(), "Hello?");

        var first = await world.WaitForStatus(firstRun, RunStatus.Completed, RunStatus.Failed);
        var callsAfterFirst = world.Model.KeysSeen.Count;
        world.Model.BeforeCall = _ => Task.CompletedTask;
        var secondRun = await world.Post(await world.NewThread(), "Hello again?");
        var second = await world.WaitForStatus(secondRun, RunStatus.Completed, RunStatus.Failed);

        first.Status.Should().Be(RunStatus.Failed);
        first.Error!.Code.Should().Be(RunReasons.SignInEnded, "a refused key with no end is the sign-in being over, not a key to check");
        (await world.Read(db => db.ModelConnectionCredentials.SingleAsync(RunWorld.Token))).Status.Should().Be(ModelSignInStatus.NeedsSignIn);
        second.Error!.Code.Should().Be(RunReasons.SignInEnded);
        world.Model.KeysSeen.Count.Should().Be(callsAfterFirst, "no model call is made once the sign-in has ended");
    }

    [Fact]
    public async Task A_403_does_not_end_the_sign_in_because_the_provider_also_answers_it_for_a_blocked_request()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Hi.")]), new TestTools());
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind) { NoEnd = true };
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        world.Model.BeforeCall = _ => Task.FromException(ModelProviderException.FromStatus(403));

        var run = await world.WaitForStatus(await world.Post(await world.NewThread(), "Hello?"), RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Failed);
        run.Error!.Code.Should().NotBe(RunReasons.SignInEnded);
        (await world.Read(db => db.ModelConnectionCredentials.SingleAsync(RunWorld.Token))).Status.Should().Be(ModelSignInStatus.Active);
    }

    #endregion

    #region Whose Sign-In

    [Fact]
    public async Task A_routine_acts_with_its_owners_sign_in_and_not_with_anyone_elses()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Here is the brief.")]));
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind);
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        var ownerId = await world.AddMember(MembershipRole.Admin);
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        List<string> spaceOwners = [.. signIn.Issued];
        await ModelCredentialsTests.SignIn(world, host, signIn, ownerId);
        var routineOwners = signIn.Issued.Except(spaceOwners).ToList();
        var schedule = await AsPerson(world, host, ownerId, services => services.GetRequiredService<ScheduleService>()
            .Create(world.BotId, new ScheduleEdit("0 9 * * *", "UTC", "Brief me.", ScheduleThreadMode.NewThread, true), ownerId, RunWorld.Token));
        schedule.Problem.Should().BeNull();
        var callsBefore = world.Model.KeysSeen.Count;

        var trial = await RunOnce(world, host, ownerId, schedule.Schedule!.Id);
        trial.Problem.Should().BeNull();
        var run = await world.WaitForStatus(trial.RunId!.Value, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        run.PrincipalUserId.Should().Be(ownerId);
        world.Model.KeysSeen.Skip(callsBefore).Should().NotBeEmpty().And.OnlyContain(key => key != null && routineOwners.Contains(key));
    }

    [Fact]
    public async Task A_delegated_run_acts_with_its_parents_persons_sign_in_and_one_with_none_is_told_to_sign_in()
    {
        var script = new ScriptedModel();
        await using var world = await RunWorld.Create(postgres, script);
        var childId = await world.NewBotBeneath(world.BotId, "Finder", "Looks things up.");
        await world.Grant(DelegateTool.Name, GrantEffect.Allow);
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind);
        var host = world.StartHost(replaceServices: services => services.AddSingleton<IModelSignIn>(signIn));
        var memberId = await world.AddMember(MembershipRole.Member);
        var withoutId = await world.AddMember(MembershipRole.Member);
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);
        List<string> spaceOwners = [.. signIn.Issued];
        await ModelCredentialsTests.SignIn(world, host, signIn, memberId);
        var members = signIn.Issued.Except(spaceOwners).ToList();
        world.Script.Then(
            [new ToolCallOutput("d1", DelegateTool.Name, JsonSerializer.Serialize(new { bot_id = childId, task = "Find it." }))],
            [new TextOutput("Found it.")],
            [new TextOutput("Finder found it.")]);
        var callsBefore = world.Model.KeysSeen.Count;
        var threadId = await ThreadOf(world, memberId);

        var post = await world.PostRaw(threadId, "Ask Finder.", asUser: memberId);
        var root = await world.WaitForStatus(post.Run!.Id, RunStatus.Completed, RunStatus.Failed);

        root.Status.Should().Be(RunStatus.Completed, root.Error?.Message);
        var child = (await world.TransactAs(world.SpaceId, memberId, services => services.GetRequiredService<DroverDbContext>().Runs.AsNoTracking()
            .Where(run => run.RootRunId == root.Id && run.Id != root.Id).ToListAsync(RunWorld.Token))).Should().ContainSingle().Subject;
        child.PrincipalUserId.Should().Be(memberId);
        List<string?> keys = [.. world.Model.KeysSeen.Skip(callsBefore)];
        keys.Should().HaveCount(3, "the parent's two calls and the child's one");
        keys.Should().OnlyContain(key => key != null && members.Contains(key), "the child acts for the parent's person");

        var callsThen = world.Model.KeysSeen.Count;
        var withoutThread = await ThreadOf(world, withoutId);
        var refused = await world.PostRaw(withoutThread, "Ask Finder.", asUser: withoutId);
        var failed = await world.WaitForStatus(refused.Run!.Id, RunStatus.Completed, RunStatus.Failed);

        failed.Status.Should().Be(RunStatus.Failed);
        failed.Error!.Code.Should().Be(RunReasons.SignInRequired);
        world.Model.KeysSeen.Count.Should().Be(callsThen, "no model call, and so no delegation, is made for a person with no sign-in");
    }

    #endregion

    #region Connection Calls

    [Fact]
    public async Task A_refresh_that_lost_its_connection_cannot_claim_matching_saved_ids_are_fresh()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var host = world.IdleHost();
        world.Model.Discover = async cancellation =>
        {
            await world.Read(db => db.ModelConnections.Where(connection => connection.Id == world.ConnectionId)
                .ExecuteUpdateAsync(change => change.SetProperty(connection => connection.BaseUrl, "https://changed.example.test/"), cancellation));
            return [new ModelInfo("scripted", "New name", new ModelCapabilities(), [])];
        };

        var tenant = host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId);
        ModelRefresh? refresh = null;
        await tenant.InScope(async services => refresh = await services.GetRequiredService<ModelConnectionService>()
            .RefreshModels(world.ConnectionId, RunWorld.Token));

        refresh!.Failure.Should().Be(ModelFailure.Rejected);
        refresh.Catalog.Should().ContainSingle(entry => entry.Model == "scripted" && entry.DisplayName == "Scripted");
    }

    [Fact]
    public async Task An_empty_or_unusable_plan_response_does_not_report_saved_models_as_fresh()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind);
        var host = world.IdleHost(services => services.AddSingleton<IModelSignIn>(signIn));
        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);

        var tenant = host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId);
        ModelRefresh? refresh = null;
        await tenant.InScope(async services => refresh = await services.GetRequiredService<ModelConnectionService>()
            .RefreshModels(world.ConnectionId, RunWorld.Token));

        refresh!.Failure.Should().Be(ModelFailure.Rejected);
        refresh.Catalog.Should().NotBeEmpty();

        world.Model.Discover = _ => Task.FromResult<IReadOnlyList<ModelInfo>>(
            [new ModelInfo(new string('x', CatalogUpsert.MaxModelIdLength + 1), "Too long", new ModelCapabilities(), [])]);
        await tenant.InScope(async services => refresh = await services.GetRequiredService<ModelConnectionService>()
            .RefreshModels(world.ConnectionId, RunWorld.Token));

        refresh!.Failure.Should().Be(ModelFailure.Rejected, "the provider named a model the catalog could not store");
    }

    [Fact]
    public async Task A_test_and_a_refresh_with_a_token_that_runs_out_soon_each_renew_it_once_and_succeed_and_a_sign_in_lists_the_models()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel());
        var signIn = new FakeModelSignIn(ScriptedModelProvider.ConnectionKind) { Lifetime = TimeSpan.FromMinutes(2) };
        var host = world.IdleHost(services => services.AddSingleton<IModelSignIn>(signIn));

        await ModelCredentialsTests.SignIn(world, host, signIn, world.UserId);

        signIn.Refreshes.Should().Be(1, "listing the models after the sign-in renewed the short-lived token first");
        host.Log.Tail().Should().NotContain("could not be listed after a sign-in");

        ProviderCheck<ConnectionTestResult>? test = null;
        ModelRefresh? refresh = null;
        var tenant = host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId);
        await tenant.InScope(async services => test = await services.GetRequiredService<ModelConnectionService>().Test(world.ConnectionId, RunWorld.Token));
        signIn.Refreshes.Should().Be(2);
        world.Model.Discover = _ => Task.FromResult<IReadOnlyList<ModelInfo>>(
            [new ModelInfo("gpt-6.3-astra", "Astra", new ModelCapabilities(), [])]);
        await tenant.InScope(async services => refresh = await services.GetRequiredService<ModelConnectionService>().RefreshModels(world.ConnectionId, RunWorld.Token));

        test!.Result!.Succeeded.Should().BeTrue(test.Message);
        refresh!.Failure.Should().BeNull(refresh.Message);
        refresh.Message.Should().Be("Your provider listed one model.");
        refresh.Catalog.Should().Contain(entry => entry.Model == "gpt-6.3-astra" && entry.State == AvailabilityState.Available);
        signIn.Refreshes.Should().Be(3, "each call renewed the token once");
    }

    #endregion

    #region Private Methods

    private static Task<Guid> ThreadOf(RunWorld world, Guid userId) =>
        world.TransactAs(world.SpaceId, userId, async services =>
            (await services.GetRequiredService<ThreadService>().Create(world.BotId, "Mine", userId, RunWorld.Token))!.Id);

    private static async Task<ScheduleTrial> RunOnce(RunWorld world, EngineHost host, Guid userId, Guid scheduleId)
    {
        await using var scope = host.Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(world.SpaceId, userId);
        return await scope.ServiceProvider.GetRequiredService<ScheduleFiring>().RunOnce(world.BotId, scheduleId, userId, RunWorld.Token);
    }

    private static async Task<T> AsPerson<T>(RunWorld world, EngineHost host, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = host.Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(world.SpaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(RunWorld.Token);
        var result = await work(scope.ServiceProvider);
        await transaction.Commit(RunWorld.Token);
        return result;
    }

    #endregion
}
