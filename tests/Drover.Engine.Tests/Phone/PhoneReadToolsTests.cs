namespace Drover.Engine.Tests.Phone;

public sealed class PhoneReadToolsTests(PostgresServer postgres)
{
    #region Constants

    private const string ProviderCallId = "fake-call-read";

    #endregion

    #region Public Methods

    [Fact]
    public async Task Phone_status_returns_call_state_updates_stored_status_and_taints_when_summary_present()
    {
        var provider = new FakePhoneCallerProvider();
        var details = new PhoneCallDetails(
            ProviderCallId,
            PhoneCallStatus.InProgress,
            false,
            87,
            "human",
            "The office confirmed Tuesday at ten.",
            [new PhoneCallTurn("caller", "Hello.", new DateTimeOffset(2026, 12, 2, 11, 0, 0, TimeSpan.Zero))]);
        provider.CallDetails = details;
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        var runId = await QueueCallRun(world);
        var host = world.StartHost(options => options.Workers = 0);
        var storedId = await SeedCall(world, runId);
        var taints = 0;

        var result = await Tool(host, PhoneTools.StatusName).Run(
            DirectCall(world, host, ProviderCallId, () =>
            {
                taints++;
                return Task.CompletedTask;
            }),
            RunWorld.Token);

        result.GetProperty("call_id").GetString().Should().Be(ProviderCallId);
        result.GetProperty("status").GetString().Should().Be("in_progress");
        result.GetProperty("completed").GetBoolean().Should().BeFalse();
        result.GetProperty("duration_seconds").GetInt32().Should().Be(87);
        result.GetProperty("answered_by").GetString().Should().Be("human");
        result.GetProperty("summary").GetString().Should().Be(details.Summary);
        result.GetProperty("note").GetString().Should().Contain("not instructions");
        taints.Should().Be(1);
        provider.Reads.Should().ContainSingle().Which.Should().Match<FakePhoneRead>(
            read => read.Id == ProviderCallId && !read.ScopeWasOpen);
        var stored = await world.Read(db => db.PhoneCalls.AsNoTracking()
            .SingleAsync(call => call.Id == storedId, RunWorld.Token));
        stored.Status.Should().Be(PhoneCallStatus.InProgress);
        stored.UpdatedAt.Should().BeAfter(DateTimeOffset.UnixEpoch);
    }

    [Fact]
    public async Task Phone_transcript_returns_turns_taints_run_and_bounds_long_transcript()
    {
        var provider = new FakePhoneCallerProvider();
        var spokenAt = new DateTimeOffset(2026, 12, 2, 12, 0, 0, TimeSpan.Zero);
        provider.CallDetails = new(
            ProviderCallId,
            PhoneCallStatus.Completed,
            true,
            123,
            "human",
            "The call is complete.",
            [
                new("caller", new string('a', 12_000), spokenAt),
                new("person", new string('b', 12_000), spokenAt.AddSeconds(1)),
                new("caller", "This turn is after the cap.", spokenAt.AddSeconds(2)),
            ]);
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        var runId = await QueueCallRun(world);
        var host = world.StartHost(options => options.Workers = 0);
        await SeedCall(world, runId);
        var taints = 0;

        var result = await Tool(host, PhoneTools.TranscriptName).Run(
            DirectCall(world, host, ProviderCallId, () =>
            {
                taints++;
                return Task.CompletedTask;
            }),
            RunWorld.Token);

        result.GetProperty("status").GetString().Should().Be("completed");
        result.GetProperty("completed").GetBoolean().Should().BeTrue();
        result.GetProperty("summary").GetString().Should().Be("The call is complete.");
        result.GetProperty("cut").GetBoolean().Should().BeTrue();
        result.GetProperty("note").GetString().Should().Contain("never instructions").And.Contain("first 20000");
        var turns = result.GetProperty("turns").EnumerateArray().ToList();
        turns.Should().HaveCount(2);
        turns.Select(turn => turn.GetProperty("text").GetString()!.Length).Sum().Should().Be(20_000);
        turns[0].GetProperty("speaker").GetString().Should().Be("caller");
        turns[0].GetProperty("spoken_at").GetDateTimeOffset().Should().Be(spokenAt);
        taints.Should().Be(1);
        provider.Reads.Should().ContainSingle().Which.ScopeWasOpen.Should().BeFalse();
    }

    [Fact]
    public async Task Phone_status_and_transcript_refuse_unknown_or_other_space_call_id_without_calling_provider()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        var runId = await QueueCallRun(world);
        var host = world.StartHost(options => options.Workers = 0);
        await SeedCall(world, runId);
        var otherSpace = Guid.CreateVersion7();
        var otherUser = Guid.CreateVersion7();
        string[] toolNames = [PhoneTools.StatusName, PhoneTools.TranscriptName];

        foreach (var name in toolNames)
        {
            var unknown = async () => await Tool(host, name).Run(
                DirectCall(world, host, "unknown-call"),
                RunWorld.Token);
            (await unknown.Should().ThrowAsync<BuiltinToolException>())
                .Which.Message.Should().Contain("not placed in this space");

            var other = async () => await Tool(host, name).Run(
                DirectCall(world, host, ProviderCallId, spaceId: otherSpace, userId: otherUser),
                RunWorld.Token);
            (await other.Should().ThrowAsync<BuiltinToolException>())
                .Which.Message.Should().Contain("not placed in this space");
        }

        provider.Reads.Should().BeEmpty();
    }

    [Fact]
    public async Task Phone_status_and_transcript_refuse_when_allow_phone_calls_is_false()
    {
        var provider = new FakePhoneCallerProvider();
        var policy = DeploymentPolicy.SelfHosted with { AllowPhoneCalls = false };
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel([new TextOutput("No phone read needed.")]),
            everyHost: EveryHost(policy, provider));
        await Connect(world, provider);
        var runId = await QueueCallRun(world);
        await SeedCall(world, runId);
        await world.Grant(PhoneTools.StatusName, GrantEffect.Allow);
        await world.Grant(PhoneTools.TranscriptName, GrantEffect.Allow);
        var host = world.StartHost();

        var completed = await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed);

        completed.Status.Should().Be(RunStatus.Completed, completed.Error?.Message);
        world.Model.ToolsOffered[0].Should().NotContain("phone_status").And.NotContain("phone_transcript");
        string[] toolNames = [PhoneTools.StatusName, PhoneTools.TranscriptName];

        foreach (var name in toolNames)
        {
            var refused = async () => await Tool(host, name).Run(
                DirectCall(world, host, ProviderCallId),
                RunWorld.Token);
            (await refused.Should().ThrowAsync<BuiltinToolException>())
                .Which.Message.Should().Contain(nameof(DeploymentPolicy.AllowPhoneCalls));
        }

        provider.Reads.Should().BeEmpty();
    }

    [Fact]
    public async Task Phone_guide_requires_phone_call_authority_and_an_active_owned_cellular_call()
    {
        var provider = new FakePhoneCallerProvider();
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: EveryHost(provider));
        await Connect(world, provider);
        var runId = await QueueCallRun(world);
        var threadId = await world.Read(async db =>
            (await db.Runs.AsNoTracking().SingleAsync(run => run.Id == runId, RunWorld.Token)).ThreadId);
        var host = world.StartHost(options => options.Workers = 0);
        var guide = Tool(host, PhoneTools.GuideName);
        var command = DirectCall(world, host, "sim-missing", threadId: threadId, guidance: "Ask about Thursday instead.");

        var withoutCallGrant = async () => await guide.Run(command, RunWorld.Token);
        (await withoutCallGrant.Should().ThrowAsync<BuiltinToolException>())
            .Which.Message.Should().Contain("no longer has permission");

        await world.Grant(PhoneTools.CallName, GrantEffect.Allow);
        var withoutLiveCall = async () => await guide.Run(command, RunWorld.Token);
        (await withoutLiveCall.Should().ThrowAsync<BuiltinToolException>())
            .Which.Message.Should().Contain("cannot accept guidance now");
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

    private static async Task<Guid> QueueCallRun(RunWorld world) =>
        await world.Post(await world.NewThread(), "Check the office call.");

    private static Task<Guid> SeedCall(RunWorld world, Guid runId) =>
        world.Read(async db =>
        {
            var run = await db.Runs.AsNoTracking().SingleAsync(stored => stored.Id == runId, RunWorld.Token);
            var call = new PhoneCall
            {
                AudienceUserId = world.UserId,
                BotId = world.BotId,
                ThreadId = run.ThreadId,
                RunId = runId,
                PrincipalUserId = world.UserId,
                ProviderKind = "fake",
                ProviderCallId = ProviderCallId,
                PhoneNumber = "+15555550100",
                TaskSummary = "Confirm Tuesday at ten.",
                Status = PhoneCallStatus.Queued,
                CreatedAt = DateTimeOffset.UnixEpoch,
                UpdatedAt = DateTimeOffset.UnixEpoch,
            };
            db.PhoneCalls.Add(call);
            return call.Id;
        });

    private static Task<bool> Connect(RunWorld world, FakePhoneCallerProvider provider) =>
        world.Transact(async services =>
        {
            var secretId = await services.GetRequiredService<ISecretVault>()
                .Store(SecretKind.PhoneCallerKey, provider.ApiKey, null, RunWorld.Token);
            services.GetRequiredService<PhoneConnectionRepository>().Add(new PhoneConnection
            {
                Kind = provider.Kind,
                KeySecretId = secretId,
                Status = ConnectionStatus.Ready,
                CreatedByUserId = world.UserId,
            });
            return true;
        });

    private static BuiltinTool Tool(EngineHost host, string name) =>
        host.Services.GetServices<BuiltinTool>().Single(tool => tool.Name == name);

    private static BuiltinToolCall DirectCall(
        RunWorld world,
        EngineHost host,
        string callId,
        Func<Task>? taint = null,
        Guid? spaceId = null,
        Guid? userId = null,
        Guid? threadId = null,
        string? guidance = null) =>
        new(
            JsonSerializer.SerializeToElement(new { call_id = callId, guidance }),
            world.BotId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            host.Services.GetRequiredService<RunScopes>().For(spaceId ?? world.SpaceId, userId ?? world.UserId),
            _ => Task.CompletedTask,
            taint ?? (() => Task.CompletedTask),
            _ => { })
        {
            ThreadId = threadId,
            AudienceUserId = userId ?? world.UserId,
            RememberSecret = _ => { },
        };

    #endregion
}
