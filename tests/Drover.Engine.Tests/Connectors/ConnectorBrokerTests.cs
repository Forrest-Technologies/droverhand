namespace Drover.Engine.Tests.Connectors;

/// <summary>
/// <see cref="ConnectorBroker"/> and <see cref="ConnectorHub"/> over real PostgreSQL and the real run engine, driven
/// by a scripted in-process connector and <see cref="FakeTimeProvider"/>.
/// </summary>
public sealed class ConnectorBrokerTests(PostgresServer postgres)
{
    #region In-Process Wakes

    [Fact]
    public async Task Claim_wakes_on_insert_without_polling()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var hub = host.Services.GetRequiredService<ConnectorHub>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var claimTask = broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        await hub.WaitForOpenClaim(connector.Id, RunWorld.Token);

        // FakeTimeProvider is never advanced; the insert signal alone must wake the waiting claim.
        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo wake"}"""),
            RunWorld.Token);

        var claimed = await claimTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        claimed.Job.Should().NotBeNull();
        claimed.Job!.Kind.Should().Be("run");

        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);
    }

    [Fact]
    public async Task Result_wakes_the_waiting_call_without_polling()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.ReadFile,
            JsonElement.Parse("""{"path":"README.md"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        // FakeTimeProvider is never advanced; the result signal alone must wake RunJob.
        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, JsonElement.Parse("""{"content":"hello"}""")),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Result.GetProperty("content").GetString().Should().Be("hello");
    }

    [Fact]
    public async Task A_job_inserted_just_before_the_claim_registers_is_still_returned()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var inserted = 0;
        Task<ConnectorJobOutcome>? runTask = null;
        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        // Hook runs strictly between the empty database read and the claim's wait.
        broker.BeforeClaimWait = async ct =>
        {
            if (Interlocked.Exchange(ref inserted, 1) == 0)
            {
                runTask = broker.RunJob(
                    seededCall,
                    connector.Id,
                    ConnectorJobKind.ListFiles,
                    JsonElement.Parse("""{"path":"."}"""),
                    ct);
                await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), ct);
            }
        };

        // FakeTimeProvider is never advanced: the waiter armed before the read must still catch the wake.
        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token).WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        claimed.Job.Should().NotBeNull();
        claimed.Job!.Kind.Should().Be("list_files");

        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, JsonElement.Parse("""{"entries":[]}""")),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask!.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
    }

    #endregion

    #region Leases, Timeouts, And Cancellation

    [Fact]
    public async Task A_lost_lease_fails_the_call_with_the_stopped_answering_sentence_and_deletes_the_row()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's laptop");
        var seededCall = await SeedCall(world);

        var parked = NextArmedWait(broker);
        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"sleep 999"}"""),
            RunWorld.Token);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // The call must see the claim and arm its timer for the lease before the clock moves.
        parked = NextArmedWait(broker);
        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // No heartbeat arrives for 45 seconds; lease runs out and broker confirms on re-read.
        clock.Advance(ConnectorBroker.LeaseDuration);

        var failure = await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
            .Should().ThrowAsync<BuiltinToolException>();
        failure.Which.Message.Should().Be(
            "Sam's laptop stopped answering. Check the connector is running there, then ask again.");

        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task An_unclaimed_job_fails_after_30_seconds()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's laptop");
        var seededCall = await SeedCall(world);

        var parked = NextArmedWait(broker);
        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo nobody"}"""),
            RunWorld.Token);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // Advance 29 seconds: still waiting. The call wakes on its fallback timer and arms for the last second.
        parked = NextArmedWait(broker);
        clock.Advance(TimeSpan.FromSeconds(29));
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        runTask.IsCompleted.Should().BeFalse();

        // Advance the final second to hit 30 seconds unclaimed.
        clock.Advance(TimeSpan.FromSeconds(1));

        var failure = await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
            .Should().ThrowAsync<BuiltinToolException>();
        failure.Which.Message.Should().Be(
            "Sam's laptop is not connected. Start the connector there and try again.");

        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task A_connector_not_seen_for_60_seconds_fails_at_once()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's laptop");
        var seededCall = await SeedCall(world);

        clock.Advance(ConnectorService.ConnectedWindow);

        var failure = await FluentActions.Awaiting(() => broker.RunJob(
                seededCall,
                connector.Id,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo stale"}"""),
                RunWorld.Token))
            .Should().ThrowAsync<BuiltinToolException>();
        failure.Which.Message.Should().Be(
            "Sam's laptop is not connected. Start the connector there and try again.");

        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task A_cancelled_run_ends_the_call_at_once_and_the_next_heartbeat_says_cancel()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        using var runCancel = new CancellationTokenSource();
        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"sleep 60"}"""),
            runCancel.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        await runCancel.CancelAsync();

        await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
            .Should().ThrowAsync<OperationCanceledException>();

        (await CountAllJobs(world)).Should().Be(0);

        var heartbeat = await broker.Heartbeat(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            claimed.Job.ClaimId,
            RunWorld.Token);
        heartbeat.Should().Be(HeartbeatJobOutcome.Cancel);
    }

    #endregion

    #region Output, Limits, Cleanup, And Tenancy

    [Fact]
    public async Task Output_becomes_tool_output_events_in_order_and_redacted()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        var secret = RunWorld.NewModelKey();
        var connectorId = Guid.Empty;
        var credentialStamp = Guid.Empty;
        ConnectorBroker? liveBroker = null;

        var tools = new TestTools().AddWithCall("test.connector_run", ToolSensitivity.Read, async (call, ct) =>
        {
            var outcome = await liveBroker!.RunJob(
                call,
                connectorId,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo test"}"""),
                ct);
            return outcome.Result;
        });

        var script = new ScriptedModel(
            [new ToolCallOutput("c1", "test_connector_run")],
            [new TextOutput("Finished.")]);

        await using var world = await RunWorld.Create(
            postgres,
            script,
            tools,
            secret,
            everyHost: services => services.AddSingleton<TimeProvider>(clock));

        var connector = await SeedConnector(world, clock.GetUtcNow());
        connectorId = connector.Id;
        credentialStamp = connector.CredentialStamp;

        var host = world.StartHost();
        liveBroker = host.Services.GetRequiredService<ConnectorBroker>();

        var runId = await world.Post(await world.NewThread(), "Run on my laptop");

        // Scripted connector claims the job as soon as the run inserts it, streams output, and posts result.
        var claimed = await liveBroker.Claim(
            world.SpaceId,
            world.UserId,
            connectorId,
            credentialStamp,
            RunWorld.Token).WaitAsync(TimeSpan.FromSeconds(10), RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        var job = claimed.Job!;
        (await liveBroker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connectorId,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, "line-1\n"),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
        (await liveBroker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connectorId,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, $"token={secret}\n"),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
        (await liveBroker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connectorId,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stderr, $"err={secret}\n"),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);

        (await liveBroker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connectorId,
            job.Id,
            new ConnectorJobResultRequest(job.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);

        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var events = await world.ReadEvents(runId);
        events.Should().OnlyContain(stored => !stored.Data.Contains(secret, StringComparison.Ordinal));

        var types = events.Select(stored => stored.Type).ToList();
        var outputs = events
            .Where(stored => stored.Type == RunEventTypes.ToolOutput)
            .Select(RunWorld.Data<ToolOutput>)
            .ToList();

        outputs.Should().NotBeEmpty();
        string.Concat(outputs.Where(output => output.Stream == ToolOutputChunk.Stdout).Select(output => output.Text))
            .Should().Be($"line-1\ntoken={Redactor.Mark}\n");
        string.Concat(outputs.Where(output => output.Stream == ToolOutputChunk.Stderr).Select(output => output.Text))
            .Should().Be($"err={Redactor.Mark}\n");
        types.IndexOf(RunEventTypes.ToolOutput).Should().BeGreaterThan(types.IndexOf(RunEventTypes.ToolStarted));
        types.LastIndexOf(RunEventTypes.ToolOutput).Should().BeLessThan(types.IndexOf(RunEventTypes.ToolCompleted));
    }

    [Fact]
    public async Task Output_past_the_cap_is_dropped_and_the_result_says_truncated()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);

        // MaxToolResultCharacters = 200 -> per-job output cap = 100 characters.
        var host = world.IdleHost(services => services.Configure<RunOptions>(options => options.MaxToolResultCharacters = 200));
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());

        List<ToolOutputChunk> received = [];
        var seededCall = await SeedCall(world, chunk =>
        {
            received.Add(chunk);
            return Task.CompletedTask;
        });

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"yes"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        var job = claimed.Job!;

        // Three 60-character chunks (180 total): first 100 accepted, remaining 80 dropped; route still answers Accepted (204).
        (await broker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, new string('A', 60)),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
        (await broker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, new string('B', 60)),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
        (await broker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, new string('C', 60)),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);

        (await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobResultRequest(job.ClaimId, JsonElement.Parse("""{"exitCode":0,"truncated":false}""")),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var delivered = string.Concat(received.Select(chunk => chunk.Text));

        delivered.Should().Be($"{new string('A', 60)}{new string('B', 40)}");
        delivered.Should().HaveLength(100);
        outcome.Truncated.Should().BeTrue();
        outcome.Result.GetProperty("truncated").GetBoolean().Should().BeTrue();
    }

    [Fact]
    public async Task The_ninth_job_is_refused_as_busy()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's laptop");

        using var cts = new CancellationTokenSource();
        List<Task<ConnectorJobOutcome>> active = [];

        try
        {
            for (var index = 0; index < ConnectorBroker.MaxActiveJobsPerConnector; index++)
            {
                var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                broker.OnJobWaitEntered = () => waitEntered.TrySetResult();
                var call = await SeedCall(world);
                active.Add(broker.RunJob(
                    call,
                    connector.Id,
                    ConnectorJobKind.Run,
                    JsonElement.Parse("""{"command":"sleep 10"}"""),
                    cts.Token));
                await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
            }

            // Claim one of the eight so active includes both queued and claimed jobs.
            var claimed = await broker.Claim(
                world.SpaceId,
                world.UserId,
                connector.Id,
                connector.CredentialStamp,
                RunWorld.Token);
            claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

            var ninthCall = await SeedCall(world);
            var failure = await FluentActions.Awaiting(() => broker.RunJob(
                    ninthCall,
                    connector.Id,
                    ConnectorJobKind.Run,
                    JsonElement.Parse("""{"command":"echo ninth"}"""),
                    RunWorld.Token))
                .Should().ThrowAsync<BuiltinToolException>();
            failure.Which.Message.Should().Be("Sam's laptop is busy.");
        }
        finally
        {
            await cts.CancelAsync();

            foreach (var task in active)
            {
                await FluentActions.Awaiting(() => task).Should().ThrowAsync<OperationCanceledException>();
            }
        }
    }

    [Fact]
    public async Task No_job_row_remains_after_result_timeout_lease_loss_or_cancel()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's laptop");

        // 1. Result
        {
            var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            broker.OnJobWaitEntered = () => waitEntered.TrySetResult();
            var runTask = broker.RunJob(
                await SeedCall(world),
                connector.Id,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo ok"}"""),
                RunWorld.Token);
            await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

            var claimed = await broker.Claim(
                world.SpaceId,
                world.UserId,
                connector.Id,
                connector.CredentialStamp,
                RunWorld.Token);
            (await broker.SubmitResult(
                world.SpaceId,
                world.UserId,
                connector.Id,
                claimed.Job!.Id,
                new ConnectorJobResultRequest(claimed.Job.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
                RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
            await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
            (await CountAllJobs(world)).Should().Be(0, "no row may remain after a result");
        }

        // 2. Unclaimed timeout (30s)
        {
            await TouchConnector(world, connector.Id, clock.GetUtcNow());
            var parked = NextArmedWait(broker);
            var runTask = broker.RunJob(
                await SeedCall(world),
                connector.Id,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo timeout"}"""),
                RunWorld.Token);
            await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

            clock.Advance(ConnectorBroker.UnclaimedTimeout);
            await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
                .Should().ThrowAsync<BuiltinToolException>();
            (await CountAllJobs(world)).Should().Be(0, "no row may remain after an unclaimed timeout");
        }

        // 3. Lease loss (45s)
        {
            await TouchConnector(world, connector.Id, clock.GetUtcNow());
            var parked = NextArmedWait(broker);
            var runTask = broker.RunJob(
                await SeedCall(world),
                connector.Id,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo lost"}"""),
                RunWorld.Token);
            await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

            parked = NextArmedWait(broker);
            var claimed = await broker.Claim(
                world.SpaceId,
                world.UserId,
                connector.Id,
                connector.CredentialStamp,
                RunWorld.Token);
            claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
            await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

            clock.Advance(ConnectorBroker.LeaseDuration);
            await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
                .Should().ThrowAsync<BuiltinToolException>();
            (await CountAllJobs(world)).Should().Be(0, "no row may remain after lease loss");
        }

        // 4. Cancel
        {
            await TouchConnector(world, connector.Id, clock.GetUtcNow());
            var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            broker.OnJobWaitEntered = () => waitEntered.TrySetResult();
            using var cancel = new CancellationTokenSource();
            var runTask = broker.RunJob(
                await SeedCall(world),
                connector.Id,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo cancel"}"""),
                cancel.Token);
            await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

            await cancel.CancelAsync();
            await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token))
                .Should().ThrowAsync<OperationCanceledException>();
            (await CountAllJobs(world)).Should().Be(0, "no row may remain after cancellation");
        }
    }

    [Fact]
    public async Task No_tenant_scope_is_open_while_the_call_waits()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());

        var scopeOpenOnWait = true;
        var scopeOpenOnOutput = true;
        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () =>
        {
            scopeOpenOnWait = TenantScope.IsOpenInCurrentFlow;
            waitEntered.TrySetResult();
        };

        var seededCall = await SeedCall(world, _ =>
        {
            scopeOpenOnOutput = TenantScope.IsOpenInCurrentFlow;
            return Task.CompletedTask;
        });

        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo scope"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        scopeOpenOnWait.Should().BeFalse("no TenantScope may be open in the waiting flow");
        (await world.CountOpenTransactions()).Should().Be(0, "PostgreSQL must see zero idle-in-transaction connections while waiting");

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        var job = claimed.Job!;

        (await broker.SubmitOutput(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobOutputRequest(job.ClaimId, ToolOutputChunk.Stdout, "hello\n"),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);
        (await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobResultRequest(job.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            RunWorld.Token)).Outcome.Should().Be(JobWriteOutcome.Accepted);

        await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        scopeOpenOnOutput.Should().BeFalse("output delivery must not run inside an open TenantScope");
    }

    #endregion

    #region Screen Results

    [Fact]
    public async Task Screen_result_bytes_never_reach_the_job_row()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);
        var picture = SamplePicture(64 * 1024);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        // The row as it stands once the result has committed and before the waiting call takes and deletes it.
        ConnectorJob? storedRow = null;
        broker.AfterResultStored = async () =>
            storedRow = await world.Read(db => db.ConnectorJobs.AsNoTracking().SingleAsync(RunWorld.Token));

        var runTask = broker.RunScreenJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"window":"7"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        // FakeTimeProvider is never advanced: the picture and the wake both come through the hub.
        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"width":1280,"height":800}"""),
                Picture: picture),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().Equal(picture);
        Names(outcome.Result).Should().BeEquivalentTo("width", "height");

        // The row holds the width and the height and nothing else.
        storedRow.Should().NotBeNull();
        storedRow!.Status.Should().Be(ConnectorJobStatus.Done);
        var stored = storedRow.Result!.Value;
        Names(stored).Should().BeEquivalentTo("payload", "isError");
        stored.GetProperty("isError").GetBoolean().Should().BeFalse();
        Names(stored.GetProperty("payload")).Should().BeEquivalentTo("width", "height");
        stored.GetProperty("payload").GetProperty("width").GetInt32().Should().Be(1280);
        stored.GetProperty("payload").GetProperty("height").GetInt32().Should().Be(800);
        JsonSerializer.Serialize(storedRow).Should().NotContain(Convert.ToBase64String(picture)[..64]);
        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task A_jpeg_reaches_the_waiting_call_and_junk_is_still_refused()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);
        var jpeg = SamplePicture(16 * 1024, [0xFF, 0xD8, 0xFF, 0xE0]);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunScreenJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"window":"7","side":512,"quality":60}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        var size = JsonElement.Parse("""{"width":512,"height":288}""");

        var junk = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, size, Picture: SamplePicture(1024, [0x47, 0x49, 0x46, 0x38])),
            RunWorld.Token);
        junk.Outcome.Should().Be(JobWriteOutcome.Invalid);
        junk.Problem.Should().Be("A picture must be a PNG or a JPEG.");

        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, size, Picture: jpeg),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().Equal(jpeg);
        PictureFormat.MediaType(outcome.Picture).Should().Be(PictureFormat.Jpeg);
        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task No_waiter_drops_the_bytes_and_fails_the_call()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var waitingBroker = world.IdleHost().Services.GetRequiredService<ConnectorBroker>();

        // A second host shares only the database, so its hub holds no waiter for the job.
        var otherBroker = world.IdleHost().Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);
        var picture = SamplePicture(64 * 1024);

        var parked = NextArmedWait(waitingBroker);
        var runTask = waitingBroker.RunScreenJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"window":"7"}"""),
            RunWorld.Token);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        // The call must see the claim and arm its timer again before the clock moves.
        parked = NextArmedWait(waitingBroker);
        var claimed = await waitingBroker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var submitted = await otherBroker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"width":1280,"height":800}"""),
                Picture: picture),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var storedRow = await world.Read(db => db.ConnectorJobs.AsNoTracking().SingleAsync(RunWorld.Token));
        var stored = storedRow.Result!.Value;
        Names(stored).Should().BeEquivalentTo("payload", "isError");
        stored.GetProperty("isError").GetBoolean().Should().BeTrue();
        Names(stored.GetProperty("payload")).Should().BeEquivalentTo("error");
        stored.GetProperty("payload").GetProperty("error").GetString()
            .Should().Be("The picture did not arrive. Try again.");
        JsonSerializer.Serialize(storedRow).Should().NotContain(Convert.ToBase64String(picture)[..64]);
        runTask.IsCompleted.Should().BeFalse();

        // Nothing woke the call in its own process; it finds the failed result on its next re-read of the row.
        clock.Advance(ConnectorBroker.FallbackPollInterval);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeTrue();
        outcome.Picture.Should().BeNull();
        outcome.Result.GetProperty("error").GetString().Should().Be(ConnectorBroker.PictureLostSentence);
        (await CountAllJobs(world)).Should().Be(0);
    }

    [Fact]
    public async Task Screen_result_over_4_MB_is_refused()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunScreenJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"window":"7"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        var refused = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"width":1280,"height":800}"""),
                Picture: SamplePicture(ConnectorBroker.MaxPictureBytes + 1)),
            RunWorld.Token);
        refused.Outcome.Should().Be(JobWriteOutcome.TooLarge);
        refused.Problem.Should().Be("A picture must be at most 4 MiB.");

        // The refusal changed nothing: the job is still claimed and the call still waits.
        var row = await world.Read(db => db.ConnectorJobs.AsNoTracking().SingleAsync(RunWorld.Token));
        row.Status.Should().Be(ConnectorJobStatus.Claimed);
        row.Result.Should().BeNull();
        runTask.IsCompleted.Should().BeFalse();

        // A picture of exactly the limit is taken.
        var largest = SamplePicture(ConnectorBroker.MaxPictureBytes);
        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"width":1280,"height":800}"""),
                Picture: largest),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.Picture.Should().BeSameAs(largest);
    }

    [Fact]
    public async Task A_picture_for_a_job_that_takes_none_or_that_is_not_a_PNG_is_refused()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var seededCall = await SeedCall(world);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo no picture"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);

        var notWanted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job!.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"exitCode":0}"""),
                Picture: SamplePicture(1024)),
            RunWorld.Token);
        notWanted.Outcome.Should().Be(JobWriteOutcome.Invalid);
        notWanted.Problem.Should().Be("This job takes no picture.");

        var notPng = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(
                claimed.Job.ClaimId,
                JsonElement.Parse("""{"exitCode":0}"""),
                Picture: new byte[1024]),
            RunWorld.Token);
        notPng.Outcome.Should().Be(JobWriteOutcome.Invalid);
        notPng.Problem.Should().Be("A picture must be a PNG or a JPEG.");

        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            claimed.Job.Id,
            new ConnectorJobResultRequest(claimed.Job.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().BeNull();
    }

    [Fact]
    public async Task A_picture_reaches_only_the_waiter_of_its_own_connector_space_and_person()
    {
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        await using var world = await CreateWorld(clock);
        var host = world.IdleHost();
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        var hub = host.Services.GetRequiredService<ConnectorHub>();
        var connector = await SeedConnector(world, clock.GetUtcNow());
        var otherConnector = await SeedConnector(world, clock.GetUtcNow(), name: "Sam's desktop");
        var seededCall = await SeedCall(world);
        var picture = SamplePicture(1024);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunScreenJob(
            seededCall,
            connector.Id,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"window":"7"}"""),
            RunWorld.Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        var claimed = await broker.Claim(
            world.SpaceId,
            world.UserId,
            connector.Id,
            connector.CredentialStamp,
            RunWorld.Token);
        claimed.Outcome.Should().Be(ClaimJobOutcome.Assigned);
        var job = claimed.Job!;

        // Knowing the job id and its claim id is not enough: another space, another person, or another connector of
        // the same person finds no waiter, and the hub keeps none of the bytes.
        hub.OfferPicture(job.Id, connector.Id, Guid.CreateVersion7(), world.UserId, job.ClaimId, picture)
            .Should().Be(ConnectorHub.PictureOffer.NoWaiter);
        hub.OfferPicture(job.Id, connector.Id, world.SpaceId, Guid.CreateVersion7(), job.ClaimId, picture)
            .Should().Be(ConnectorHub.PictureOffer.NoWaiter);

        var fromOther = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            otherConnector.Id,
            job.Id,
            new ConnectorJobResultRequest(job.ClaimId, JsonElement.Parse("""{"width":1,"height":1}"""), Picture: picture),
            RunWorld.Token);
        fromOther.Outcome.Should().Be(JobWriteOutcome.Conflict);
        runTask.IsCompleted.Should().BeFalse();

        // The job's own connector then answers with no picture; nothing offered before is handed to the call.
        var submitted = await broker.SubmitResult(
            world.SpaceId,
            world.UserId,
            connector.Id,
            job.Id,
            new ConnectorJobResultRequest(job.ClaimId, JsonElement.Parse("""{"width":1280,"height":800}""")),
            RunWorld.Token);
        submitted.Outcome.Should().Be(JobWriteOutcome.Accepted);

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().BeNull();
    }

    #endregion

    #region Test Setup

    private Task<RunWorld> CreateWorld(FakeTimeProvider clock) =>
        RunWorld.Create(
            postgres,
            new ScriptedModel(),
            everyHost: services => services.AddSingleton<TimeProvider>(clock));

    private static async Task<Connector> SeedConnector(
        RunWorld world,
        DateTimeOffset now,
        string name = "Sam's laptop") =>
        await world.Transact(async services =>
        {
            var connector = new Connector
            {
                AudienceUserId = world.UserId,
                Name = name,
                Platform = "macos",
                Version = "1.0.0",
                PairedAt = now,
                LastSeenAt = now,
                CreatedAt = now,
            };
            services.GetRequiredService<ConnectorRepository>().Add(connector);
            await Task.CompletedTask;
            return connector;
        });

    private static Task<bool> TouchConnector(RunWorld world, Guid connectorId, DateTimeOffset seenAt) =>
        world.Transact(async services =>
        {
            var connector = await services.GetRequiredService<ConnectorRepository>().Get(connectorId, RunWorld.Token);
            connector!.LastSeenAt = seenAt;
            return true;
        });

    private static async Task<BuiltinToolCall> SeedCall(
        RunWorld world,
        Func<ToolOutputChunk, Task>? onOutput = null)
    {
        var threadId = await world.NewThread();
        var (runId, toolCallId) = await world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var tool = await db.Tools.AsNoTracking().FirstAsync(RunWorld.Token);
            var runId = Guid.CreateVersion7();
            db.Runs.Add(new Run
            {
                Id = runId,
                ThreadId = threadId,
                BotId = world.BotId,
                PrincipalUserId = world.UserId,
                Trigger = RunTrigger.Message,
                RootRunId = runId,
                Status = RunStatus.Running,
            });
            var callId = Guid.CreateVersion7();
            db.ToolCalls.Add(new ToolCall
            {
                Id = callId,
                AudienceUserId = world.UserId,
                RunId = runId,
                ThreadId = threadId,
                ToolId = tool.Id,
                ToolName = tool.Name,
                Arguments = JsonElement.Parse("{}"),
                Status = ToolCallStatus.Running,
                StartedAt = DateTimeOffset.UtcNow,
            });
            return (runId, callId);
        });

        var scopes = world.Hosts[^1].Services.GetRequiredService<RunScopes>();
        return new BuiltinToolCall(
            JsonElement.Parse("{}"),
            world.BotId,
            runId,
            toolCallId,
            scopes.For(world.SpaceId, world.UserId),
            onOutput ?? (_ => Task.CompletedTask),
            () => Task.CompletedTask,
            _ => { })
        {
            ThreadId = threadId,
            AudienceUserId = world.UserId,
        };
    }

    /// <summary>A sample of <paramref name="length"/> bytes that starts as a PNG does. Not a real picture.</summary>
    private static byte[] SamplePicture(int length) =>
        SamplePicture(length, [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]);

    /// <summary>A sample of <paramref name="length"/> bytes that starts with <paramref name="start"/>. Not a real picture.</summary>
    private static byte[] SamplePicture(int length, byte[] start)
    {
        var picture = new byte[length];
        new Random(1520).NextBytes(picture);
        start.CopyTo(picture, 0);
        return picture;
    }

    private static IEnumerable<string> Names(JsonElement element) =>
        element.EnumerateObject().Select(property => property.Name);

    private static Task<int> CountAllJobs(RunWorld world) =>
        world.Read(db => db.ConnectorJobs.AsNoTracking().CountAsync(RunWorld.Token));

    /// <summary>
    /// Completes when the broker next arms a wait's timer. The timer is sized from a read of the clock, so moving a
    /// fake clock before then can land between that read and the timer, which then never fires.
    /// </summary>
    private static Task NextArmedWait(ConnectorBroker broker)
    {
        var armed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnWaitArmed = () => armed.TrySetResult();
        return armed.Task;
    }

    #endregion
}
