namespace Drover.Engine.Tests.Phone;

public sealed class PhoneCallToolTests(PostgresServer postgres)
{
    #region Private Fields

    private const string FullTask =
        """
        Introduce yourself as calling for River Studio, confirm Tuesday at ten,
        and ask whether a different time is needed. Read no other script.
        """;

    private const string FirstSentence =
        "Hello, I am calling for River Studio to confirm your appointment.";

    #endregion

    #region Offering

    [Fact]
    public async Task A_bot_without_a_phone_call_grant_is_never_offered_phone_call()
    {
        var provider = new FakePhoneCallerProvider();
        var script = new ScriptedModel([new TextOutput("No call needed.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        world.StartHost();

        var run = await world.WaitForStatus(
            await world.Post(await world.NewThread(), "Say hello."),
            RunStatus.Completed,
            RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Model.ToolsOffered[0].Should().NotContain("phone_call");
    }

    [Fact]
    public async Task Phone_call_is_not_offered_when_no_ready_provider_declares_calls()
    {
        var provider = new FakePhoneCallerProvider(capabilities: PhoneCapabilities.Sms);
        var script = new ScriptedModel([new TextOutput("No calling provider is available.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var run = await world.WaitForStatus(
            await world.Post(await world.NewThread(), "Call someone."),
            RunStatus.Completed,
            RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        world.Model.ToolsOffered[0].Should().NotContain("phone_call");
    }

    [Fact]
    public async Task Phone_call_uses_the_only_ready_calling_provider()
    {
        var calling = new FakePhoneCallerProvider("calling", "Calling phone");
        var messaging = new FakePhoneCallerProvider("messaging", "Messaging phone", PhoneCapabilities.Sms);
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(
            postgres,
            script,
            everyHost: EveryHost(calling, messaging));
        await Connect(world, calling);
        await Connect(world, messaging);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var run = await world.WaitForStatus(
            await world.Post(await world.NewThread(), "Confirm the appointment."),
            RunStatus.Completed,
            RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        calling.Calls.Should().ContainSingle();
        messaging.Calls.Should().BeEmpty();
        calling.Calls.Single().ScopeWasOpen.Should().BeFalse("a tenant transaction never crosses a provider call");
    }

    [Fact]
    public async Task Phone_call_with_two_providers_and_no_provider_named_is_refused_without_dialing()
    {
        var first = new FakePhoneCallerProvider("first", "First phone");
        var second = new FakePhoneCallerProvider("second", "Second phone");
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(first, second));
        await Connect(world, first);
        await Connect(world, second);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Confirm the appointment.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        first.Calls.Should().BeEmpty();
        second.Calls.Should().BeEmpty();
        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value.GetRawText();
        result.Should().Contain("First phone").And.Contain("Second phone");
    }

    [Fact]
    public async Task Phone_call_approval_keeps_the_provider_shown_on_the_card()
    {
        var approved = new FakePhoneCallerProvider("approved", "Approved phone");
        var replacement = new FakePhoneCallerProvider("replacement", "Replacement phone");
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(approved, replacement));
        await Connect(world, approved);
        await Connect(world, replacement, ConnectionStatus.Pending);
        var host = world.StartHost();
        var tool = Tool(host);
        var request = DirectCall(world, host, CallArguments());
        var preparation = await tool.PrepareApproval!(request, RunWorld.Token);
        await world.Read(async db =>
        {
            var connections = await db.PhoneConnections.ToListAsync(RunWorld.Token);
            connections.Single(connection => connection.Kind == approved.Kind).Status = ConnectionStatus.Pending;
            connections.Single(connection => connection.Kind == replacement.Kind).Status = ConnectionStatus.Ready;
            return true;
        });
        var bound = DirectCall(world, host, preparation.Arguments.GetRawText());

        var refused = async () => await tool.Run(bound, RunWorld.Token);

        preparation.Arguments.GetProperty("provider").GetString().Should().Be(approved.Kind);
        (await refused.Should().ThrowAsync<BuiltinToolException>())
            .Which.Message.Should().Contain("Approved phone");
        approved.Calls.Should().BeEmpty();
        replacement.Calls.Should().BeEmpty();
    }

    #endregion

    #region Grants And Approval

    [Fact]
    public async Task Phone_call_with_an_ask_grant_is_refused_without_showing_an_approval()
    {
        var provider = new FakePhoneCallerProvider();
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Ask);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().BeEmpty();
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Failed);
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task Phone_call_with_an_allow_grant_dials_without_an_approval_card()
    {
        var provider = new FakePhoneCallerProvider();
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().ContainSingle();
        (await world.ReadEvents(runId)).Should()
            .NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
    }

    [Fact]
    public async Task A_refused_phone_call_leaves_no_phone_record()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(
            postgres,
            CallThenText(CallArguments()),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Ask);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().BeEmpty();
        (await world.Read(db => db.PhoneCalls.AsNoTracking().CountAsync(RunWorld.Token))).Should().Be(0);
    }

    [Fact]
    public async Task An_allowed_phone_call_places_the_call_persists_a_row_and_returns_an_id()
    {
        var provider = new FakePhoneCallerProvider();
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var toolCall = (await world.ReadToolCalls(runId)).Single();
        var placed = provider.Calls.Should().ContainSingle().Which;
        placed.ScopeWasOpen.Should().BeFalse();
        var stored = await world.Read(db => db.PhoneCalls.AsNoTracking().SingleAsync(RunWorld.Token));
        stored.Should().Match<PhoneCall>(call =>
            call.BotId == world.BotId
            && call.ThreadId == toolCall.ThreadId
            && call.RunId == runId
            && call.PrincipalUserId == world.UserId
            && call.ProviderKind == provider.Kind
            && call.ProviderCallId == placed.Id
            && call.PhoneNumber == placed.Request.PhoneNumber
            && call.TaskSummary == placed.Request.Task
            && call.Status == PhoneCallStatus.Queued);
        var result = (await world.ReadToolCalls(runId)).Single().Result!.Value;
        result.GetProperty("call_id").GetString().Should().Be(placed.Id);
        result.GetProperty("status").GetString().Should().Be("queued");
        result.GetProperty("provider").GetString().Should().Be(provider.Kind);

        var audit = await world.Transact(services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(stored.Id, RunWorld.Token));
        audit.Should().ContainSingle(entry =>
            entry.Action == "phone.call_placed"
            && entry.ActorKind == ActorKind.Bot
            && entry.ActorId == world.BotId
            && entry.Data.GetProperty("for_user_id").GetGuid() == world.UserId);
    }

    [Fact]
    public async Task Two_refused_calls_record_their_own_number_without_dialing()
    {
        var provider = new FakePhoneCallerProvider();
        var first = CallArguments();
        var second = CallArguments(phoneNumber: "+15555550101");
        second.Should().NotBe(first, "the two scripted calls must ask for different numbers");
        var script = new ScriptedModel(
            [new ToolCallOutput("call-a", "phone_call", first)],
            [new ToolCallOutput("call-b", "phone_call", second)],
            [new TextOutput("Both calls are complete.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Ask);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call two offices.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var calls = await world.ReadToolCalls(runId);
        calls.Should().HaveCount(2).And.OnlyContain(call => call.Status == ToolCallStatus.Failed);
        calls.Select(call => call.Arguments.GetProperty("phone_number").GetString())
            .Should().BeEquivalentTo("+15555550100", "+15555550101");
        provider.Calls.Should().BeEmpty();
    }

    [Fact]
    public async Task An_unattended_scheduled_run_refuses_a_phone_call_without_saved_permission()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(
            postgres,
            CallThenText(CallArguments()),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Ask);
        var runId = await world.Post(await world.NewThread(), "Routine call.");
        await world.Read(async db =>
        {
            var run = await db.Runs.SingleAsync(found => found.Id == runId, RunWorld.Token);
            run.Trigger = RunTrigger.Schedule;
            return true;
        });
        world.StartHost();

        var waiting = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Waiting, RunStatus.Failed);

        waiting.Status.Should().Be(RunStatus.Completed, waiting.Error?.Message);
        provider.Calls.Should().BeEmpty();
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Failed);
    }

    #endregion

    #region Refusals

    [Fact]
    public async Task Phone_call_clamps_max_duration_to_deployment_policy()
    {
        var provider = new FakePhoneCallerProvider();
        var policy = DeploymentPolicy.SelfHosted with { MaxPhoneCallMinutes = 5 };
        await using var world = await RunWorld.Create(
            postgres,
            CallThenText(CallArguments(maxDuration: 60)),
            everyHost: EveryHost(policy, provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var run = await world.WaitForStatus(
            await world.Post(await world.NewThread(), "Call the office."),
            RunStatus.Completed,
            RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().ContainSingle().Which.Request.MaxDurationMinutes.Should().Be(5);
    }

    [Fact]
    public async Task Phone_call_refuses_invalid_e164_number_without_calling_provider()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: EveryHost(provider));
        var host = world.StartHost();
        var call = DirectCall(world, host, CallArguments(phoneNumber: "(555) 555-0100"));

        var refused = async () => await Tool(host).Run(call, RunWorld.Token);

        (await refused.Should().ThrowAsync<BuiltinToolException>()).Which.Message.Should().Contain("E.164");
        provider.Calls.Should().BeEmpty();
    }

    [Fact]
    public async Task Phone_call_refuses_when_allow_phone_calls_is_false_or_connection_not_ready()
    {
        var offProvider = new FakePhoneCallerProvider();
        var offPolicy = DeploymentPolicy.SelfHosted with { AllowPhoneCalls = false };
        await using (var offWorld = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(offPolicy, offProvider)))
        {
            await Connect(offWorld, offProvider);
            var host = offWorld.StartHost();
            var refused = async () => await Tool(host).Run(DirectCall(offWorld, host, CallArguments()), RunWorld.Token);

            (await refused.Should().ThrowAsync<BuiltinToolException>())
                .Which.Message.Should().Contain(nameof(DeploymentPolicy.AllowPhoneCalls));
            offProvider.Calls.Should().BeEmpty();
        }

        var missingProvider = new FakePhoneCallerProvider();
        await using var missingWorld = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(missingProvider));
        var missingHost = missingWorld.StartHost();
        var missing = async () => await Tool(missingHost).Run(
            DirectCall(missingWorld, missingHost, CallArguments()),
            RunWorld.Token);

        (await missing.Should().ThrowAsync<BuiltinToolException>())
            .Which.Message.Should().Contain("no ready phone provider");
        missingProvider.Calls.Should().BeEmpty();
    }

    [Fact]
    public async Task Phone_call_does_not_leak_api_key_in_result_or_errors()
    {
        var provider = new FakePhoneCallerProvider { FailWithKey = true };
        var script = CallThenText(CallArguments());
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        var events = JsonSerializer.Serialize(await world.ReadEvents(runId));
        var calls = JsonSerializer.Serialize(await world.ReadToolCalls(runId));
        var modelRequests = JsonSerializer.Serialize(script.Requests);
        events.Should().NotContain(provider.ApiKey);
        calls.Should().NotContain(provider.ApiKey);
        modelRequests.Should().NotContain(provider.ApiKey);
    }

    #endregion

    #region Records

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Deleting_a_conversation_with_a_placed_phone_call_removes_it(bool keepUsage)
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(postgres, CallThenText(CallArguments()), everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var threadId = await world.NewThread();
        var run = await world.WaitForStatus(
            await world.Post(threadId, "Call the office."),
            RunStatus.Completed,
            RunStatus.Failed);
        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        (await world.Read(db => db.PhoneCalls.AsNoTracking().CountAsync(call => call.ThreadId == threadId, RunWorld.Token)))
            .Should().Be(1);

        var removedFiles = await world.Transact(services =>
            services.GetRequiredService<ThreadRepository>().Delete(threadId, keepUsage, RunWorld.Token));

        removedFiles.Should().BeEmpty();
        (await world.Read(db => db.PhoneCalls.AsNoTracking().CountAsync(call => call.ThreadId == threadId, RunWorld.Token)))
            .Should().Be(0);
        (await world.Read(db => db.Threads.AsNoTracking().CountAsync(thread => thread.Id == threadId, RunWorld.Token)))
            .Should().Be(0);
    }

    [Fact]
    public async Task A_call_whose_record_cannot_be_saved_reports_the_placed_call_instead_of_failing()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(postgres, new ScriptedModel(), everyHost: EveryHost(provider));
        await Connect(world, provider);
        var host = world.StartHost();
        var call = DirectCall(world, host, CallArguments());

        // The call is placed for a conversation the record's foreign keys cannot find, so the insert fails after the
        // provider accepted the call. The tool must still report the call the provider placed.
        var placed = await Tool(host).Run(call, RunWorld.Token);

        provider.Calls.Should().ContainSingle();
        placed.GetProperty("call_id").GetString().Should().Be(provider.Calls.Single().Id);
        placed.GetProperty("note").GetString().Should().Contain("could not be saved");
        host.Log.Tail().Should().Contain("could not be saved", "the failure is logged, never swallowed");
        (await world.Read(db => db.PhoneCalls.AsNoTracking().CountAsync(RunWorld.Token))).Should().Be(0);
    }

    [Fact]
    public async Task A_phone_call_asked_again_with_the_same_id_is_not_dialed_twice()
    {
        var provider = new FakePhoneCallerProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("phone-call", "phone_call", CallArguments())],
            [new ToolCallOutput("phone-call", "phone_call", CallArguments())],
            [new TextOutput("The call is complete.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call the office.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().ContainSingle("a call the row has already settled is never dialed again");
        (await world.ReadToolCalls(runId)).Single().Status.Should().Be(ToolCallStatus.Completed);
    }

    [Theory]
    [InlineData("911", "emergency or premium-rate")]
    [InlineData("+19005550100", "emergency or premium-rate")]
    [InlineData("(555) 555-0100", "E.164")]
    public async Task A_call_that_would_be_refused_asks_nobody_and_is_refused(string phoneNumber, string refusal)
    {
        var provider = new FakePhoneCallerProvider();
        var script = new ScriptedModel(
            [new ToolCallOutput("call-1", "phone_call", CallArguments(phoneNumber: phoneNumber))],
            [new TextOutput("That number cannot be dialed.")]);
        await using var world = await RunWorld.Create(postgres, script, everyHost: EveryHost(provider));
        await Connect(world, provider);
        await world.Grant(PhoneTools.CallName, GrantEffect.Ask);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Call this number.");
        var run = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        run.Status.Should().Be(RunStatus.Completed, run.Error?.Message);
        provider.Calls.Should().BeEmpty();
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.ToolApprovalRequested);
        (await world.Read(db => db.PhoneCalls.AsNoTracking().CountAsync(RunWorld.Token))).Should().Be(0);
        var call = (await world.ReadToolCalls(runId)).Single();
        call.Status.Should().Be(ToolCallStatus.Failed);
        call.Result!.Value.GetProperty("error").GetString().Should().Contain(refusal);
    }

    #endregion

    #region Private Methods

    private static Action<IServiceCollection> EveryHost(params IPhoneCallerProvider[] providers) =>
        EveryHost(DeploymentPolicy.SelfHosted, providers);

    private static Action<IServiceCollection> EveryHost(
        DeploymentPolicy policy,
        params IPhoneCallerProvider[] providers) => services =>
        {
            services.AddSingleton<IOptions<DeploymentPolicyOptions>>(
                Options.Create(new DeploymentPolicyOptions { Rules = policy }));

            foreach (var provider in providers)
            {
                services.AddSingleton(provider);
                services.AddSingleton<IPhoneCallerProvider>(provider);
            }
        };

    private static ScriptedModel CallThenText(string arguments) =>
        new(
            [new ToolCallOutput("phone-call", "phone_call", arguments)],
            [new TextOutput("The call is complete.")]);

    private static string CallArguments(
        string phoneNumber = "+15555550100",
        int maxDuration = 5,
        string? provider = null)
    {
        Dictionary<string, object?> arguments = new()
        {
            ["phone_number"] = phoneNumber,
            ["task"] = FullTask,
            ["voice"] = "warm",
            ["max_duration_minutes"] = maxDuration,
            ["first_sentence"] = FirstSentence,
        };

        if (provider is not null)
        {
            arguments["provider"] = provider;
        }

        return JsonSerializer.Serialize(arguments);
    }

    private static Task<bool> Connect(
        RunWorld world,
        FakePhoneCallerProvider provider,
        ConnectionStatus status = ConnectionStatus.Ready) =>
        world.Transact(async services =>
        {
            var secretId = await services.GetRequiredService<ISecretVault>()
                .Store(SecretKind.PhoneCallerKey, provider.ApiKey, null, RunWorld.Token);
            services.GetRequiredService<PhoneConnectionRepository>().Add(new PhoneConnection
            {
                Kind = provider.Kind,
                KeySecretId = secretId,
                Status = status,
                CreatedByUserId = world.UserId,
            });
            return true;
        });

    private static BuiltinTool Tool(EngineHost host) =>
        host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == PhoneTools.CallName);

    private static BuiltinToolCall DirectCall(RunWorld world, EngineHost host, string arguments) =>
        new(
            JsonElement.Parse(arguments),
            world.BotId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { })
        {
            ThreadId = Guid.CreateVersion7(),
            Redact = text => text.Replace(world.ModelKey, "[redacted]", StringComparison.Ordinal),
            RememberSecret = _ => { },
        };

    #endregion
}
