namespace Drover.Server.Tests;

/// <summary>
/// HTTP job channel tests (<c>/api/connector/jobs/claim</c>, <c>heartbeat</c>, <c>output</c>, <c>result</c>) against
/// the real in-process server and PostgreSQL, driven by a scripted connector with real <c>ConnectorBearer</c> tokens.
/// </summary>
public sealed class ConnectorJobTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Private Fields

    private readonly FakeTimeProvider clock = new(DateTimeOffset.UtcNow);

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<TimeProvider>(clock);

    #endregion

    #region Claims And Isolation

    [Fact]
    public async Task An_empty_claim_answers_204_after_25_seconds()
    {
        var owner = await SeedPerson("empty-claim-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Idle Mac");
        var hub = Services.GetRequiredService<ConnectorHub>();
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var connectorClient = NewConnectorClient(paired.AccessToken);

        // Age last_seen_at past 60 seconds so we also prove an open claim counts as connected.
        await SetLastSeen(paired.ConnectorId, clock.GetUtcNow() - TimeSpan.FromMinutes(5));

        var claimTask = connectorClient.PostAsync("/api/connector/jobs/claim", content: null, Token);
        await WaitUntil(() => hub.WaitingClaimCount(paired.ConnectorId) == 1, TimeSpan.FromSeconds(30));

        using (var listResponse = await member.Get($"/api/spaces/{owner.SpaceId}/connectors"))
        {
            listResponse.StatusCode.Should().Be(HttpStatusCode.OK);
            var listed = (await listResponse.Content.ReadFromJsonAsync<List<ConnectorSummary>>(Token))!;
            listed.Should().ContainSingle().Which.Connected.Should().BeTrue("an open claim counts as connected");
        }

        // At 24 seconds the long poll must still be open. It wakes on its fallback timer and arms for the last second.
        var parked = NextArmedWait(broker);
        clock.Advance(TimeSpan.FromSeconds(24));
        await parked.WaitAsync(TimeSpan.FromSeconds(30), Token);
        claimTask.IsCompleted.Should().BeFalse();

        // At 25 seconds it answers 204 No Content.
        clock.Advance(TimeSpan.FromSeconds(1));
        using var response = await claimTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        response.StatusCode.Should().Be(HttpStatusCode.NoContent);
    }

    [Fact]
    public async Task A_job_is_handed_out_once()
    {
        var owner = await SeedPerson("claim-once-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Race Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var hub = Services.GetRequiredService<ConnectorHub>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo once"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        var claimTasks = Enumerable.Range(0, 20)
            .Select(_ => NewConnectorClient(paired.AccessToken).PostAsync("/api/connector/jobs/claim", content: null, Token))
            .ToArray();

        // Wait until the single winner claims the job and all 19 other claims are parked waiting before advancing 25s.
        var first = await Task.WhenAny(claimTasks).WaitAsync(TimeSpan.FromSeconds(10), Token);
        (await first).StatusCode.Should().Be(HttpStatusCode.OK);

        await WaitUntil(() => hub.WaitingClaimCount(paired.ConnectorId) == 19, TimeSpan.FromSeconds(10));
        clock.Advance(ConnectorBroker.ClaimLongPollTimeout);

        var responses = await Task.WhenAll(claimTasks).WaitAsync(TimeSpan.FromSeconds(10), Token);

        try
        {
            var winners = responses.Where(response => response.StatusCode == HttpStatusCode.OK).ToList();
            winners.Should().ContainSingle();
            responses.Count(response => response.StatusCode == HttpStatusCode.NoContent).Should().Be(19);

            var assignment = (await winners[0].Content.ReadFromJsonAsync<ConnectorJobAssignment>(Token))!;
            using var resultResponse = await PostResult(
                paired.AccessToken,
                assignment.Id,
                new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}""")));
            resultResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);

            var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
            outcome.IsError.Should().BeFalse();
        }
        finally
        {
            foreach (var response in responses)
            {
                response.Dispose();
            }
        }
    }

    [Fact]
    public async Task A_second_connector_of_the_same_person_cannot_claim_heartbeat_or_answer_it()
    {
        var owner = await SeedPerson("two-connectors-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var laptopA = await PairConnector(member, owner.SpaceId, name: "Laptop A");
        var laptopB = await PairConnector(member, owner.SpaceId, name: "Laptop B");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var hub = Services.GetRequiredService<ConnectorHub>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            laptopA.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo private"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        // Laptop B must not claim Laptop A's job.
        var claimBTask = NewConnectorClient(laptopB.AccessToken).PostAsync("/api/connector/jobs/claim", content: null, Token);
        await WaitUntil(() => hub.WaitingClaimCount(laptopB.ConnectorId) == 1, TimeSpan.FromSeconds(30));
        clock.Advance(ConnectorBroker.ClaimLongPollTimeout);
        using (var claimB = await claimBTask.WaitAsync(TimeSpan.FromSeconds(30), Token))
        {
            claimB.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        // Laptop A claims the job.
        var assignment = await ClaimOne(laptopA.AccessToken);

        // Laptop B tries to heartbeat, stream output, and submit a result for Laptop A's job: all refused with 409.
        using (var hb = await PostHeartbeat(laptopB.AccessToken, assignment.Id, assignment.ClaimId))
        {
            hb.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        using (var output = await PostOutput(
            laptopB.AccessToken,
            assignment.Id,
            new ConnectorJobOutputRequest(assignment.ClaimId, ToolOutputChunk.Stdout, "spoofed")))
        {
            output.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        using (var res = await PostResult(
            laptopB.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":99}"""))))
        {
            res.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        // Laptop A's job is untouched and completes cleanly.
        using (var ok = await PostResult(
            laptopA.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            ok.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);
    }

    [Fact]
    public async Task Another_members_connector_never_sees_the_job()
    {
        var owner = await SeedPerson("member-iso-owner");
        var other = await SeedMember(owner.SpaceId, "member-iso-other", MembershipRole.Member);
        var ownerClient = await SignIn(owner.Email, owner.Password);
        var otherClient = await SignIn(other.Email, other.Password);

        var ownerLaptop = await PairConnector(ownerClient, owner.SpaceId, name: "Owner Mac");
        var otherLaptop = await PairConnector(otherClient, owner.SpaceId, name: "Other Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var hub = Services.GetRequiredService<ConnectorHub>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            ownerLaptop.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo owner-only"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        // Another member's connector never sees or claims the job.
        var otherClaimTask = NewConnectorClient(otherLaptop.AccessToken).PostAsync("/api/connector/jobs/claim", content: null, Token);
        await WaitUntil(() => hub.WaitingClaimCount(otherLaptop.ConnectorId) == 1, TimeSpan.FromSeconds(30));
        clock.Advance(ConnectorBroker.ClaimLongPollTimeout);
        using (var otherClaim = await otherClaimTask.WaitAsync(TimeSpan.FromSeconds(30), Token))
        {
            otherClaim.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        // Owner claims the job.
        var assignment = await ClaimOne(ownerLaptop.AccessToken);

        // Even with the exact job and claim ids, another member's connector sees nothing under PostgreSQL RLS.
        using (var otherOutput = await PostOutput(
            otherLaptop.AccessToken,
            assignment.Id,
            new ConnectorJobOutputRequest(assignment.ClaimId, ToolOutputChunk.Stdout, "intrusion")))
        {
            otherOutput.StatusCode.Should().Be(HttpStatusCode.Gone);
        }

        using (var otherResult = await PostResult(
            otherLaptop.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":77}"""))))
        {
            otherResult.StatusCode.Should().Be(HttpStatusCode.Gone);
        }

        // Owner completes the job cleanly.
        using (var ownerResult = await PostResult(
            ownerLaptop.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            ownerResult.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);
    }

    #endregion

    #region Claims, Heartbeats, Leases, And Removal

    [Fact]
    public async Task A_wrong_claim_id_gets_409()
    {
        var owner = await SeedPerson("wrong-claim-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Claim Guard Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo guard"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        var assignment = await ClaimOne(paired.AccessToken);
        var wrongClaimId = Guid.CreateVersion7();

        using (var hb = await PostHeartbeat(paired.AccessToken, assignment.Id, wrongClaimId))
        {
            hb.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        using (var output = await PostOutput(
            paired.AccessToken,
            assignment.Id,
            new ConnectorJobOutputRequest(wrongClaimId, ToolOutputChunk.Stdout, "wrong")))
        {
            output.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        using (var res = await PostResult(
            paired.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(wrongClaimId, JsonElement.Parse("""{"exitCode":1}"""))))
        {
            res.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        // The real claim id still completes the job.
        using (var ok = await PostResult(
            paired.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            ok.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);
    }

    [Fact]
    public async Task A_heartbeat_renews_the_lease()
    {
        var owner = await SeedPerson("heartbeat-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Steady Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"long-job"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        var assignment = await ClaimOne(paired.AccessToken);
        var initialLease = assignment.LeaseExpiresAt;

        // Advance 30s and renew; lease moves out by 45s from now (to T+75s).
        clock.Advance(TimeSpan.FromSeconds(30));

        using (var hbResponse = await PostHeartbeat(paired.AccessToken, assignment.Id, assignment.ClaimId))
        {
            hbResponse.StatusCode.Should().Be(HttpStatusCode.OK);
            var body = (await hbResponse.Content.ReadFromJsonAsync<ConnectorJobHeartbeatResponse>(Token))!;
            body.Cancel.Should().BeFalse();
        }

        var renewedLease = await ReadLeaseExpiresAt(assignment.Id);
        renewedLease.Should().NotBeNull();
        renewedLease!.Value.Should().BeAfter(initialLease);

        // Advance another 30s (total 60s, past the original 45s lease but within the renewed 75s lease).
        clock.Advance(TimeSpan.FromSeconds(30));
        await Task.Delay(50, Token);
        runTask.IsCompleted.Should().BeFalse("the renewed lease must keep the waiting call alive");

        using (var resultResponse = await PostResult(
            paired.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            resultResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);
    }

    [Fact]
    public async Task A_result_after_the_lease_ran_out_is_refused_and_never_reaches_the_call()
    {
        var owner = await SeedPerson("late-result-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Sam's laptop");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var parked = NextArmedWait(broker);
        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"slow"}"""),
            Token);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), Token);

        // The call must see the claim and arm its timer for the lease before the clock moves.
        parked = NextArmedWait(broker);
        var assignment = await ClaimOne(paired.AccessToken);
        await parked.WaitAsync(TimeSpan.FromSeconds(30), Token);

        // Advance past the 45-second lease so the broker fails the call and deletes the row.
        clock.Advance(ConnectorBroker.LeaseDuration);

        var failure = await FluentActions.Awaiting(() => runTask.WaitAsync(TimeSpan.FromSeconds(30), Token))
            .Should().ThrowAsync<BuiltinToolException>();
        failure.Which.Message.Should().Be(ConnectorBroker.StoppedAnsweringSentence("Sam's laptop"));

        using (var lateAfterDelete = await PostResult(
            paired.AccessToken,
            assignment.Id,
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            lateAfterDelete.StatusCode.Should().Be(HttpStatusCode.Gone);
        }

        // Also verify when the row is still present with an expired lease: /result gets 409 and writes nothing.
        var orphanJobId = await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, paired.ConnectorId, call.ToolCallId);
        var orphan = await ClaimOne(paired.AccessToken);
        orphan.Id.Should().Be(orphanJobId);

        clock.Advance(ConnectorBroker.LeaseDuration);

        using (var lateWithRow = await PostResult(
            paired.AccessToken,
            orphan.Id,
            new ConnectorJobResultRequest(orphan.ClaimId, JsonElement.Parse("""{"exitCode":0}"""))))
        {
            lateWithRow.StatusCode.Should().Be(HttpStatusCode.Conflict);
        }

        var (status, hasResult) = await ReadJobStatusAndResult(orphan.Id);
        status.Should().Be("claimed");
        hasResult.Should().BeFalse();
    }

    [Fact]
    public async Task A_heartbeat_for_a_job_whose_tool_call_is_interrupted_says_cancel_and_deletes_the_row()
    {
        var owner = await SeedPerson("interrupted-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Restart Mac");
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var jobId = await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, paired.ConnectorId, call.ToolCallId);
        var assignment = await ClaimOne(paired.AccessToken);
        assignment.Id.Should().Be(jobId);

        // Simulate restart recovery marking the tool call interrupted.
        await SetToolCallStatus(call.ToolCallId, "interrupted");

        using var response = await PostHeartbeat(paired.AccessToken, assignment.Id, assignment.ClaimId);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        var body = (await response.Content.ReadFromJsonAsync<ConnectorJobHeartbeatResponse>(Token))!;
        body.Cancel.Should().BeTrue();

        (await CountJobsForConnector(paired.ConnectorId)).Should().Be(0);
    }

    [Fact]
    public async Task Removing_the_connector_ends_an_open_claim_with_401_and_fails_live_jobs()
    {
        var owner = await SeedPerson("remove-live-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Removed Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();
        var hub = Services.GetRequiredService<ConnectorHub>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var liveJobTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"sleep 60"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

        var assignment = await ClaimOne(paired.AccessToken);
        assignment.Id.Should().NotBe(Guid.Empty);

        // Open a second long-poll claim while the live job is running.
        var openClaimTask = NewConnectorClient(paired.AccessToken).PostAsync("/api/connector/jobs/claim", content: null, Token);
        await hub.WaitForOpenClaim(paired.ConnectorId, Token);

        // Removing the connector must end the open claim with 401 within 1 second (no job) and fail the live job.
        var removedAt = Stopwatch.StartNew();
        using var deleteResponse = await member.Delete($"/api/spaces/{owner.SpaceId}/connectors/{paired.ConnectorId}");
        deleteResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);

        using var claimResponse = await openClaimTask.WaitAsync(TimeSpan.FromSeconds(1), Token);
        removedAt.Elapsed.Should().BeLessThan(TimeSpan.FromSeconds(1));
        claimResponse.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await claimResponse.Content.ReadAsStringAsync(Token)).Should().BeEmpty();

        await FluentActions.Awaiting(() => liveJobTask.WaitAsync(TimeSpan.FromSeconds(30), Token))
            .Should().ThrowAsync<BuiltinToolException>();
    }

    #endregion

    #region Limits, Shutdown, And Root Run Flags

    [Fact]
    public async Task A_result_body_over_the_limit_gets_413()
    {
        var owner = await SeedPerson("body-limit-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Big Output Mac");
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var jobId = await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, paired.ConnectorId, call.ToolCallId);
        var assignment = await ClaimOne(paired.AccessToken);
        assignment.Id.Should().Be(jobId);

        // Over 256 KiB on /output gets 413.
        var bigOutput = JsonSerializer.Serialize(new
        {
            claimId = assignment.ClaimId,
            stream = ToolOutputChunk.Stdout,
            text = new string('x', (int)ConnectorBroker.MaxOutputBodyBytes + 128),
        });
        using (var outputContent = new StringContent(bigOutput, Encoding.UTF8, "application/json"))
        using (var outputResponse = await NewConnectorClient(paired.AccessToken).PostAsync($"/api/connector/jobs/{assignment.Id}/output", outputContent, Token))
        {
            outputResponse.StatusCode.Should().Be(HttpStatusCode.RequestEntityTooLarge);
        }

        // Over 2 MiB on /result gets 413.
        var bigResult = JsonSerializer.Serialize(new
        {
            claimId = assignment.ClaimId,
            result = new { data = new string('y', (int)ConnectorBroker.MaxResultBodyBytes + 128) },
        });
        using (var resultContent = new StringContent(bigResult, Encoding.UTF8, "application/json"))
        using (var resultResponse = await NewConnectorClient(paired.AccessToken).PostAsync($"/api/connector/jobs/{assignment.Id}/result", resultContent, Token))
        {
            resultResponse.StatusCode.Should().Be(HttpStatusCode.RequestEntityTooLarge);
        }
    }

    [Fact]
    public async Task The_result_route_takes_a_picture_up_to_4_MiB_and_stores_none_of_it()
    {
        var owner = await SeedPerson("picture-limit-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Picture Mac");
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var jobId = await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, paired.ConnectorId, call.ToolCallId);
        var assignment = await ClaimOne(paired.AccessToken);
        assignment.Id.Should().Be(jobId);
        var size = JsonElement.Parse("""{"width":1280,"height":800}""");

        // One byte over 4 MiB of picture gets 413 and changes nothing.
        using (var tooLarge = await PostResult(
            paired.AccessToken,
            jobId,
            new ConnectorJobResultRequest(assignment.ClaimId, size, Picture: SamplePicture(ConnectorBroker.MaxPictureBytes + 1))))
        {
            tooLarge.StatusCode.Should().Be(HttpStatusCode.RequestEntityTooLarge);
            (await tooLarge.Content.ReadAsStringAsync(Token)).Should().Contain("A picture must be at most 4 MiB.");
        }

        (await ReadJobStatusAndResult(jobId)).Should().Be(("claimed", false));

        // Exactly 4 MiB fits the route's body limit. No call waits on this job, so the bytes are dropped and the row
        // holds the failure in words.
        var picture = SamplePicture(ConnectorBroker.MaxPictureBytes);

        using (var taken = await PostResult(
            paired.AccessToken,
            jobId,
            new ConnectorJobResultRequest(assignment.ClaimId, size, Picture: picture)))
        {
            taken.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var stored = await ReadJobResultText(jobId);
        JsonElement.Parse(stored).GetProperty("payload").GetProperty("error").GetString()
            .Should().Be(ConnectorBroker.PictureLostSentence);
        stored.Length.Should().BeLessThan(256);
    }

    [Fact]
    public async Task Open_claims_end_when_the_server_stops()
    {
        var owner = await SeedPerson("stopping-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Shutdown Mac");

        // A real host drains requests in flight before it disposes its services. The in-process server does not, so
        // the peer holds its stop, as Kestrel would, until the claim's answer has arrived.
        var answered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = NewPeerServer();
        await using var peer = server.WithWebHostBuilder(builder => builder.ConfigureServices(services =>
            services.AddSingleton<IHostedService>(new DrainRequestsInFlight(answered.Task))));
        var peerHub = peer.Services.GetRequiredService<ConnectorHub>();
        var peerClient = peer.CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri("https://localhost"),
            HandleCookies = false,
            AllowAutoRedirect = false,
        });
        peerClient.DefaultRequestHeaders.Authorization = new("Bearer", paired.AccessToken);

        var claimTask = peerClient.PostAsync("/api/connector/jobs/claim", content: null, Token);
        await WaitUntil(() => peerHub.WaitingClaimCount(paired.ConnectorId) == 1, TimeSpan.FromSeconds(30));

        // Trigger ApplicationStopping without advancing the clock: open claims must end immediately.
        peer.Services.GetRequiredService<IHostApplicationLifetime>().StopApplication();

        try
        {
            using var response = await claimTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
            response.StatusCode.Should().Be(HttpStatusCode.NoContent);
            peerHub.HasOpenClaim(paired.ConnectorId).Should().BeFalse();
        }
        finally
        {
            answered.TrySetResult();
        }
    }

    [Fact]
    public async Task Output_past_the_per_connector_rate_gets_429()
    {
        var owner = await SeedPerson("output-rate-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var laptopA = await PairConnector(member, owner.SpaceId, name: "Noisy Mac");
        var laptopB = await PairConnector(member, owner.SpaceId, name: "Quiet Mac");
        var callA = await SeedConnectorCall(owner.SpaceId, owner.UserId);
        var callB = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, laptopA.ConnectorId, callA.ToolCallId);
        await InsertQueuedJobDirectly(owner.SpaceId, owner.UserId, laptopB.ConnectorId, callB.ToolCallId);

        await using var peer = NewPeerServer(new Dictionary<string, string?>
        {
            ["Drover:SignInRateLimit:PermitLimit"] = "1000",
            ["Drover:ConnectorOutputRateLimit:PermitLimit"] = "5",
            ["Drover:ConnectorOutputRateLimit:Window"] = "00:01:00",
        });

        var clientA = CreatePeerConnectorClient(peer, laptopA.AccessToken);
        var clientB = CreatePeerConnectorClient(peer, laptopB.AccessToken);

        var jobA = await ClaimOneOn(clientA);
        var jobB = await ClaimOneOn(clientB);

        // First 5 output chunks for Laptop A succeed; the 6th hits 429.
        for (var index = 0; index < 5; index++)
        {
            using var ok = await clientA.PostAsJsonAsync(
                $"/api/connector/jobs/{jobA.Id}/output",
                new ConnectorJobOutputRequest(jobA.ClaimId, ToolOutputChunk.Stdout, $"chunk-{index}\n"),
                Token);
            ok.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        using (var throttled = await clientA.PostAsJsonAsync(
            $"/api/connector/jobs/{jobA.Id}/output",
            new ConnectorJobOutputRequest(jobA.ClaimId, ToolOutputChunk.Stdout, "chunk-over\n"),
            Token))
        {
            throttled.StatusCode.Should().Be(HttpStatusCode.TooManyRequests);
        }

        // Laptop B has its own rate-limit partition and still succeeds.
        using var otherOk = await clientB.PostAsJsonAsync(
            $"/api/connector/jobs/{jobB.Id}/output",
            new ConnectorJobOutputRequest(jobB.ClaimId, ToolOutputChunk.Stdout, "quiet-chunk\n"),
            Token);
        otherOk.StatusCode.Should().Be(HttpStatusCode.NoContent);
    }

    [Fact]
    public async Task A_job_carries_unattended_and_shared_from_the_root_run()
    {
        var owner = await SeedPerson("root-flags-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Flags Mac");
        var broker = Services.GetRequiredService<ConnectorBroker>();

        var cases = new[]
        {
            (RootTrigger: RunTrigger.Message, RootShared: false, ExpectedUnattended: false, ExpectedShared: false),
            (RootTrigger: RunTrigger.Message, RootShared: true, ExpectedUnattended: false, ExpectedShared: true),
            (RootTrigger: RunTrigger.Schedule, RootShared: false, ExpectedUnattended: true, ExpectedShared: false),
            (RootTrigger: RunTrigger.Schedule, RootShared: true, ExpectedUnattended: true, ExpectedShared: true),
        };

        foreach (var item in cases)
        {
            // Seed a delegated child run on a private child thread beneath the root run, so we prove the flags
            // always come from the root run and root thread rather than the child run.
            var call = await SeedConnectorCall(owner.SpaceId, owner.UserId, item.RootTrigger, item.RootShared);
            var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

            var runTask = broker.RunJob(
                call,
                paired.ConnectorId,
                ConnectorJobKind.Run,
                JsonElement.Parse("""{"command":"echo flags"}"""),
                Token);
            await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(30), Token);

            var assignment = await ClaimOne(paired.AccessToken);
            assignment.Unattended.Should().Be(item.ExpectedUnattended, $"root trigger {item.RootTrigger} decides unattended");
            assignment.Shared.Should().Be(item.ExpectedShared, $"root shared={item.RootShared} decides shared");

            using var done = await PostResult(
                paired.AccessToken,
                assignment.Id,
                new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}""")));
            done.StatusCode.Should().Be(HttpStatusCode.NoContent);

            await runTask.WaitAsync(TimeSpan.FromSeconds(30), Token);
        }
    }

    #endregion

    #region Private Methods

    private async Task<ConnectorJobAssignment> ClaimOne(string accessToken) =>
        await ClaimOneOn(NewConnectorClient(accessToken));

    private static async Task<ConnectorJobAssignment> ClaimOneOn(HttpClient client)
    {
        using var response = await client.PostAsync("/api/connector/jobs/claim", content: null, Token);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return (await response.Content.ReadFromJsonAsync<ConnectorJobAssignment>(Token))!;
    }

    private Task<HttpResponseMessage> PostHeartbeat(string accessToken, Guid jobId, Guid claimId) =>
        NewConnectorClient(accessToken).PostAsJsonAsync(
            $"/api/connector/jobs/{jobId}/heartbeat",
            new ConnectorJobHeartbeatRequest(claimId),
            Token);

    private Task<HttpResponseMessage> PostOutput(string accessToken, Guid jobId, ConnectorJobOutputRequest request) =>
        NewConnectorClient(accessToken).PostAsJsonAsync(
            $"/api/connector/jobs/{jobId}/output",
            request,
            Token);

    private Task<HttpResponseMessage> PostResult(string accessToken, Guid jobId, ConnectorJobResultRequest request) =>
        NewConnectorClient(accessToken).PostAsJsonAsync(
            $"/api/connector/jobs/{jobId}/result",
            request,
            Token);

    private static HttpClient CreatePeerConnectorClient(DroverFactory peer, string accessToken)
    {
        var client = peer.CreateClient(new WebApplicationFactoryClientOptions
        {
            BaseAddress = new Uri("https://localhost"),
            HandleCookies = false,
            AllowAutoRedirect = false,
        });
        client.DefaultRequestHeaders.Authorization = new("Bearer", accessToken);
        return client;
    }

    private async Task<Guid> InsertQueuedJobDirectly(Guid spaceId, Guid userId, Guid connectorId, Guid toolCallId)
    {
        var jobId = Guid.CreateVersion7();
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        provider.GetRequiredService<ConnectorJobRepository>().Add(new ConnectorJob
        {
            Id = jobId,
            AudienceUserId = userId,
            ConnectorId = connectorId,
            ToolCallId = toolCallId,
            Kind = ConnectorJobKind.Run,
            Request = JsonElement.Parse("""{"command":"echo direct"}"""),
            Status = ConnectorJobStatus.Queued,
            CreatedAt = clock.GetUtcNow(),
        });
        await work.Commit(Token);
        return jobId;
    }

    private async Task SetLastSeen(Guid connectorId, DateTimeOffset seenAt)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("UPDATE connectors SET last_seen_at = @seen WHERE id = @id", connection);
        command.Parameters.AddWithValue("seen", seenAt);
        command.Parameters.AddWithValue("id", connectorId);
        (await command.ExecuteNonQueryAsync(Token)).Should().Be(1);
    }

    private async Task SetToolCallStatus(Guid toolCallId, string status)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("UPDATE tool_calls SET status = @status WHERE id = @id", connection);
        command.Parameters.AddWithValue("status", status);
        command.Parameters.AddWithValue("id", toolCallId);
        (await command.ExecuteNonQueryAsync(Token)).Should().Be(1);
    }

    private async Task<DateTimeOffset?> ReadLeaseExpiresAt(Guid jobId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("SELECT lease_expires_at FROM connector_jobs WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", jobId);
        var value = await command.ExecuteScalarAsync(Token);
        return value is DateTimeOffset dto ? dto : value is DateTime utc ? new DateTimeOffset(utc, TimeSpan.Zero) : null;
    }

    private async Task<(string Status, bool HasResult)> ReadJobStatusAndResult(Guid jobId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("SELECT status, result IS NOT NULL FROM connector_jobs WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", jobId);
        await using var reader = await command.ExecuteReaderAsync(Token);
        (await reader.ReadAsync(Token)).Should().BeTrue();
        return (reader.GetString(0), reader.GetBoolean(1));
    }

    private async Task<string> ReadJobResultText(Guid jobId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("SELECT result::text FROM connector_jobs WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", jobId);
        return (string)(await command.ExecuteScalarAsync(Token))!;
    }

    /// <summary>A sample of <paramref name="length"/> bytes that starts as a PNG does. Not a real picture.</summary>
    private static byte[] SamplePicture(int length)
    {
        var picture = new byte[length];
        new Random(1520).NextBytes(picture);
        byte[] signature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
        signature.CopyTo(picture, 0);
        return picture;
    }

    private async Task<long> CountJobsForConnector(Guid connectorId)
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("SELECT count(*) FROM connector_jobs WHERE connector_id = @id", connection);
        command.Parameters.AddWithValue("id", connectorId);
        return (long)(await command.ExecuteScalarAsync(Token))!;
    }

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

    private static async Task WaitUntil(Func<bool> predicate, TimeSpan timeout)
    {
        var started = Stopwatch.StartNew();

        while (!predicate() && started.Elapsed < timeout)
        {
            await Task.Delay(10, Token);
        }

        predicate().Should().BeTrue("the expected concurrent state was not reached in time");
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// Holds a host's stop until <paramref name="drained"/> completes, as Kestrel holds it for requests in flight.
    /// </summary>
    private sealed class DrainRequestsInFlight(Task drained) : IHostedService
    {
        public Task StartAsync(CancellationToken cancellationToken) => Task.CompletedTask;

        public Task StopAsync(CancellationToken cancellationToken) => drained.WaitAsync(cancellationToken);
    }

    #endregion
}
