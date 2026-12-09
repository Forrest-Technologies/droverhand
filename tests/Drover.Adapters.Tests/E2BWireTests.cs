namespace Drover.Adapters.Tests;

/// <summary>The E2B adapter's wire details: Connect framing, failure mapping, network rules, and what it sends.</summary>
public sealed class E2BWireTests
{
    #region Connect Framing

    [Fact]
    public void A_frame_is_a_flag_byte_a_big_endian_length_and_the_message()
    {
        var frame = ConnectEnvelope.Frame("{}"u8);

        frame.Should().Equal(0x00, 0x00, 0x00, 0x00, 0x02, (byte)'{', (byte)'}');
    }

    [Fact]
    public async Task Frames_are_read_whole_when_they_arrive_one_byte_at_a_time()
    {
        var stream = Frames((0, """{"event":{"start":{"pid":7}}}"""), (0, """{"event":{"keepalive":{}}}"""), (2, "{}"));

        var messages = await ReadAll(new TrickleStream(stream));

        messages.Select(message => message.GetRawText()).Should().Equal(
            """{"event":{"start":{"pid":7}}}""",
            """{"event":{"keepalive":{}}}""");
    }

    [Theory]
    [InlineData("deadline_exceeded", SandboxFailure.TimedOut)]
    [InlineData("resource_exhausted", SandboxFailure.RateLimited)]
    [InlineData("unauthenticated", SandboxFailure.Unauthorized)]
    [InlineData("not_found", SandboxFailure.NotFound)]
    [InlineData("internal", SandboxFailure.Unavailable)]
    public async Task An_error_at_the_end_of_the_stream_becomes_its_failure(string code, SandboxFailure expected)
    {
        var stream = Frames((0, """{"event":{"start":{"pid":7}}}"""), (2, $$$"""{"error":{"code":"{{{code}}}","message":"secret detail"}}"""));

        var failure = await FluentActions.Awaiting(() => ReadAll(stream)).Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(expected);
        failure.Which.Message.Should().NotContain("secret detail", "the provider's own text is never passed on");
    }

    [Fact]
    public async Task A_compressed_frame_is_refused()
    {
        var failure = await FluentActions.Awaiting(() => ReadAll(Frames((1, "{}")))).Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
    }

    [Fact]
    public async Task A_frame_longer_than_the_limit_is_refused_before_it_is_read()
    {
        var header = new byte[5];
        BinaryPrimitives.WriteUInt32BigEndian(header.AsSpan(1), uint.MaxValue);

        var failure = await FluentActions.Awaiting(() => ReadAll(new MemoryStream(header))).Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task A_stream_that_stops_without_its_end_frame_or_mid_frame_is_incomplete(bool midFrame)
    {
        var whole = Frames((0, """{"event":{"start":{"pid":7}}}""")).ToArray();
        var cut = midFrame ? whole[..^3] : whole;

        var failure = await FluentActions.Awaiting(() => ReadAll(new MemoryStream(cut))).Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
    }

    [Theory]
    [InlineData("""{"event":{"end":{"exited":true,"status":"exit status 0"}}}""", 0)]
    [InlineData("""{"event":{"end":{"exitCode":-1,"exited":true}}}""", -1)]
    public void A_missing_exit_code_is_zero(string message, int expected) =>
        ProcessEvents.Read(JsonElement.Parse(message)).Should().Be(new CommandExited(expected, null));

    [Fact]
    public void Output_bytes_are_base64_and_pty_output_counts_as_stdout()
    {
        var stdout = ProcessEvents.Read(JsonElement.Parse("""{"event":{"data":{"stdout":"AP8="}}}"""));
        var pty = ProcessEvents.Read(JsonElement.Parse("""{"event":{"data":{"pty":"aGk="}}}"""));

        stdout.Should().BeOfType<CommandStdout>().Which.Data.ToArray().Should().Equal(0x00, 0xff);
        pty.Should().BeOfType<CommandStdout>().Which.Data.ToArray().Should().Equal((byte)'h', (byte)'i');
        ProcessEvents.Read(JsonElement.Parse("""{"event":{"keepalive":{}}}""")).Should().BeNull();
    }

    [Fact]
    public void Proto_times_with_nine_fraction_digits_are_read()
    {
        ProtoTime.Parse("2026-11-14T15:43:18.198870680Z").Should().Be(
            new DateTimeOffset(2026, 11, 14, 15, 43, 18, TimeSpan.Zero).AddTicks(1988706));
    }

    #endregion

    #region Failure Mapping

    [Theory]
    [InlineData(401, false, SandboxFailure.InvalidKey)]
    [InlineData(401, true, SandboxFailure.Unauthorized)]
    [InlineData(403, false, SandboxFailure.Forbidden)]
    [InlineData(403, true, SandboxFailure.Unauthorized)]
    [InlineData(402, false, SandboxFailure.QuotaExceeded)]
    [InlineData(404, false, SandboxFailure.NotFound)]
    [InlineData(408, false, SandboxFailure.RetryLater)]
    [InlineData(408, true, SandboxFailure.RetryLater)]
    [InlineData(409, false, SandboxFailure.Conflict)]
    [InlineData(409, true, SandboxFailure.Conflict)]
    [InlineData(429, false, SandboxFailure.RateLimited)]
    [InlineData(503, false, SandboxFailure.RetryLater)]
    [InlineData(502, true, SandboxFailure.Unavailable)]
    [InlineData(507, true, SandboxFailure.TooLarge)]
    public void Statuses_map_to_failures(int status, bool fromTheSandbox, SandboxFailure expected) =>
        FailureMapping.FromStatus(status, fromTheSandbox ? Plane.Sandbox : Plane.ControlPlane).Failure.Should().Be(expected);

    [Fact]
    public void Should_retry_and_an_idempotent_creation_in_progress_mean_retry_later()
    {
        FailureMapping.FromError(new ProviderError(400, null, true, null), Plane.ControlPlane).Failure
            .Should().Be(SandboxFailure.RetryLater);
        FailureMapping.FromError(new ProviderError(409, "idempotency_in_progress", null, null), Plane.ControlPlane).Failure
            .Should().Be(SandboxFailure.RetryLater);
        FailureMapping.FromError(new ProviderError(400, null, false, null), Plane.ControlPlane).Failure
            .Should().Be(SandboxFailure.Rejected);
    }

    [Fact]
    public void A_rate_limit_keeps_the_wait_the_provider_asked_for()
    {
        var failure = FailureMapping.FromError(new ProviderError(429, null, null, TimeSpan.FromSeconds(7)), Plane.ControlPlane);

        failure.RetryAfter.Should().Be(TimeSpan.FromSeconds(7));
    }

    [Fact]
    public async Task A_malformed_key_is_reported_as_an_invalid_key_without_echoing_it()
    {
        var rig = E2BRig.Start("malformed_key");

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.InvalidKey);
        rig.Handler.Requests.Single().Headers.Should().ContainKey("X-API-Key");
        failure.Which.ToString().Should().NotContain(rig.Handler.Requests.Single().Headers["X-API-Key"]);
    }

    #endregion

    #region Network Rules

    [Fact]
    public void Off_denies_all_traffic_and_create_turns_off_public_inbound_traffic()
    {
        var created = NetworkRules.ForCreate(new NetworkPolicy(NetworkAccess.Off, ["example.com"]));
        var updated = NetworkRules.ForUpdate(new NetworkPolicy(NetworkAccess.Off, []));

        created.Should().Be(created with { AllowOut = null, AllowPublicTraffic = false });
        created.DenyOut.Should().Equal("0.0.0.0/0");
        updated.AllowPublicTraffic.Should().BeNull("the update shape has no inbound setting");
        updated.DenyOut.Should().Equal("0.0.0.0/0");
    }

    [Fact]
    public void An_allowlist_allows_its_domains_and_denies_everything_else()
    {
        var rules = NetworkRules.ForUpdate(new NetworkPolicy(NetworkAccess.Allowlist, ["Example.com ", "*.pypi.org"]));

        rules.AllowOut.Should().Equal(["example.com", "*.pypi.org", .. TrustedHosts.All]);
        rules.DenyOut.Should().Equal("0.0.0.0/0");
    }

    [Theory]
    [InlineData("10.0.0.0/8")]
    [InlineData("0.0.0.0/0")]
    [InlineData("169.254.169.254")]
    [InlineData("https://example.com")]
    [InlineData("*")]
    [InlineData("")]
    public void An_allowlist_entry_that_is_not_a_domain_name_is_refused(string host)
    {
        var refusal = FluentActions.Invoking(() => NetworkRules.ForUpdate(new NetworkPolicy(NetworkAccess.Allowlist, [host])));

        refusal.Should().Throw<SandboxProviderException>().Which.Failure.Should().Be(SandboxFailure.Rejected);
    }

    [Fact]
    public void Open_still_denies_private_and_metadata_ranges()
    {
        var rules = NetworkRules.ForUpdate(new NetworkPolicy(NetworkAccess.Open, []));

        rules.AllowOut.Should().BeNull();
        rules.DenyOut.Should().BeEquivalentTo(SandboxNetworkRanges.PrivateIPv4);
        rules.DenyOut.Should().Contain(["0.0.0.0/8", "127.0.0.0/8", "192.0.0.0/24", "198.18.0.0/15", "224.0.0.0/3"]);
    }

    [Fact]
    public void The_adapter_keeps_no_range_list_of_its_own()
    {
        var lists = typeof(NetworkRules)
            .GetFields(System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic)
            .Where(field => typeof(IEnumerable<string>).IsAssignableFrom(field.FieldType) && field.FieldType != typeof(string));

        lists.Should().BeEmpty("the blocked ranges live once, in SandboxNetworkRanges");
    }

    #endregion

    #region What Is Sent

    [Fact]
    public void The_daemon_is_reached_on_the_direct_host_for_the_sandbox()
    {
        EnvdClient.Address("abc123", "e2b.dev").Should().Be(new Uri("https://49983-abc123.e2b.dev/"));
    }

    [Fact]
    public async Task Create_sends_the_template_ttl_auto_pause_metadata_network_and_idempotency_key()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);

        await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);

        var create = rig.Handler.Requests.Single();
        create.Uri.Should().Be(new Uri("https://api.e2b.dev/v2/sandboxes"));
        create.Headers["Idempotency-Key"].Should().Be(E2BRig.IdempotencyKey.ToString("D"));
        create.Json.GetProperty("templateID").GetString().Should().Be("base");
        create.Json.GetProperty("timeout").GetInt32().Should().Be(120);
        create.Json.GetProperty("autoPause").GetBoolean().Should().BeTrue();
        create.Json.GetProperty("autoPauseMemory").GetBoolean().Should().BeTrue();
        create.Json.GetProperty("metadata").GetProperty(SandboxMetadata.Space).GetString().Should().Be(E2BRig.SpaceId.ToString("D"));
        create.Json.GetProperty("metadata").GetProperty(SandboxMetadata.Group).GetString().Should().Be(E2BRig.SharingGroupId.ToString("D"));
        create.Json.GetProperty("network").GetProperty("allowPublicTraffic").GetBoolean().Should().BeFalse();
        create.Json.GetProperty("network").GetProperty("denyOut").GetArrayLength().Should().Be(SandboxNetworkRanges.PrivateIPv4.Count);
        create.Json.TryGetProperty("envVars", out _).Should().BeFalse();
    }

    [Fact]
    public async Task A_sandbox_with_a_screen_starts_from_the_small_desktop_template_with_its_display_in_the_environment()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);
        var spec = rig.Subject.Spec with { Desktop = true, Environment = new Dictionary<string, string> { ["DISPLAY"] = ":0" } };

        await rig.Subject.Provider.Create(spec, CancellationToken.None);

        var create = rig.Handler.Requests.Single();
        create.Json.GetProperty("templateID").GetString().Should().Be(E2BOptions.SmallDesktopTemplate);
        create.Json.GetProperty("envVars").GetProperty("DISPLAY").GetString().Should().Be(":0");
    }

    [Fact]
    public async Task A_sandbox_with_a_screen_starts_from_the_large_template_only_when_the_operator_names_it()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata, options => options.DesktopTemplate = E2BOptions.LargeDesktopTemplate);
        var spec = rig.Subject.Spec with { Desktop = true, Environment = new Dictionary<string, string> { ["DISPLAY"] = ":0" } };

        await rig.Subject.Provider.Create(spec, CancellationToken.None);

        rig.Handler.Requests.Single().Json.GetProperty("templateID").GetString().Should().Be("desktop");
    }

    [Fact]
    public async Task A_size_sends_its_core_count()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);

        await rig.Subject.Provider.Create(rig.Subject.Spec with { Cpu = 1 }, CancellationToken.None);

        var create = rig.Handler.Requests.Single();
        create.Json.GetProperty("cpuCount").GetInt32().Should().Be(1);
        create.Json.TryGetProperty("memoryMB", out _).Should().BeFalse("creation has no memory field");
        create.Json.TryGetProperty("memoryMb", out _).Should().BeFalse("creation has no memory field");
    }

    [Fact]
    public async Task No_size_sends_no_core_count()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);

        await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);

        rig.Handler.Requests.Single().Json.TryGetProperty("cpuCount", out _).Should().BeFalse();
    }

    [Fact]
    public async Task A_memory_size_is_refused()
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.Create(rig.Subject.Spec with { MemoryMb = 1024 }, CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.NotSupported);
        rig.Handler.Requests.Should().BeEmpty("nothing is sent for a memory size the provider cannot set");
    }

    [Fact]
    public void E2B_claims_cores_at_creation_and_not_memory()
    {
        E2BRig.Claims().Should().Match<SandboxCapabilities>(claims => claims.CpuAtCreate && !claims.MemoryAtCreate);
    }

    [Fact]
    public async Task The_first_operation_reads_the_providers_record_and_the_next_within_the_fresh_time_does_not()
    {
        var rig = E2BRig.Start(SandboxScenarios.RoundTripsBinary);
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);

        await rig.Subject.Provider.WriteFile(handle, "/home/user/probe/data.bin", new MemoryStream([1, 2]), CancellationToken.None);
        await rig.Subject.Provider.WriteFile(handle, "/home/user/probe/data.bin", new MemoryStream([3, 4]), CancellationToken.None);

        rig.Handler.Requests.Skip(1).Select(request => $"{request.Method} {request.Uri.Host}{request.Uri.AbsolutePath}").Should().Equal(
            $"GET api.e2b.dev/sandboxes/{E2BRig.SandboxId}",
            $"POST 49983-{E2BRig.SandboxId}.e2b.dev/files",
            $"POST 49983-{E2BRig.SandboxId}.e2b.dev/files");
    }

    [Fact]
    public async Task A_handle_for_another_group_is_checked_at_the_provider_even_when_the_sandbox_is_cached()
    {
        var rig = E2BRig.Start(SandboxScenarios.RoundTripsBinary);
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);

        await rig.Subject.Provider.WriteFile(handle, "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.WriteFile(
                handle with { SharingGroupId = Guid.NewGuid() },
                "/home/user/probe/data.bin",
                new MemoryStream([2]),
                CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.HandleMismatch);
        rig.Handler.Requests.TakeLast(1).Should().ContainSingle().Which.Method.Should().Be(HttpMethod.Get);
        rig.Handler.Requests.Count(request => request.Uri.AbsolutePath == "/files").Should().Be(1);
    }

    [Fact]
    public async Task Pause_forgets_the_checked_record()
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"A running sandbox pauses after a checked daemon operation.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/files","body":{}},
                {"method":"POST","path":"/sandboxes/{{{E2BRig.SandboxId}}}/pause","status":204},
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("paused")}}}}
              ]
            }
            """);
        var rig = E2BRig.Start(fixture);
        var handle = E2BRig.Handle();

        await rig.Subject.Provider.WriteFile(handle, "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);
        await rig.Subject.Provider.Pause(handle, CancellationToken.None);

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.ListFiles(handle, "/home/user", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.NotRunning);
        failure.Which.OperationNotStarted.Should().BeTrue();
        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get && request.Uri.Host == "api.e2b.dev").Should().Be(2);
    }

    [Fact]
    public async Task Destroy_forgets_the_checked_record()
    {
        var rig = E2BRig.Start(SandboxScenarios.Destroys);

        await rig.Subject.Provider.Destroy(E2BRig.Handle(), CancellationToken.None);

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.ListFiles(
                E2BRig.Handle(), "/home/user", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.NotFound);
        failure.Which.OperationNotStarted.Should().BeTrue();
        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(2);
    }

    [Theory]
    [InlineData(404)]
    [InlineData(500)]
    public async Task A_daemon_failure_forgets_the_checked_record_without_claiming_the_operation_never_started(int status)
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"A daemon operation fails after the provider record passes.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/files","status":{{{status}}},"body":{"code":"internal","message":"failed"}}
              ]
            }
            """);
        var rig = E2BRig.Start(fixture);

        for (var attempt = 0; attempt < 2; attempt++)
        {
            var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.WriteFile(
                    E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None))
                .Should().ThrowAsync<SandboxProviderException>();

            failure.Which.OperationNotStarted.Should().BeFalse();
        }

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(2);
    }

    [Fact]
    public async Task Describe_always_asks_the_provider()
    {
        var rig = E2BRig.Start(SandboxScenarios.RoundTripsBinary);

        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);
        await rig.Subject.Provider.Describe(E2BRig.Handle(), CancellationToken.None);

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get && request.Uri.Host == "api.e2b.dev").Should().Be(2);
    }

    [Fact]
    public async Task Describe_observing_a_pause_forgets_a_running_checked_record()
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"A sandbox pauses after a checked daemon operation.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/files","body":{}},
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("paused")}}}}
              ]
            }
            """);
        var rig = E2BRig.Start(fixture);

        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);
        (await rig.Subject.Provider.Describe(E2BRig.Handle(), CancellationToken.None)).State
            .Should().Be(ProviderSandboxState.Paused);
        await FluentActions.Awaiting(() => rig.Subject.Provider.ListFiles(E2BRig.Handle(), "/home/user", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(3);
    }

    [Fact]
    public async Task Describe_observing_a_gone_sandbox_forgets_a_running_checked_record()
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"A sandbox disappears after a checked daemon operation.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/files","body":{}},
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","status":404,"body":{"code":404,"message":"gone"}}
              ]
            }
            """);
        var rig = E2BRig.Start(fixture);

        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);
        (await rig.Subject.Provider.Describe(E2BRig.Handle(), CancellationToken.None)).State
            .Should().Be(ProviderSandboxState.Gone);
        await FluentActions.Awaiting(() => rig.Subject.Provider.ListFiles(E2BRig.Handle(), "/home/user", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(3);
    }

    [Fact]
    public async Task A_checked_record_expires_after_five_seconds()
    {
        var time = new FakeTimeProvider();
        var rig = E2BRig.Start(SandboxScenarios.RoundTripsBinary, time: time);

        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);
        time.Advance(TimeSpan.FromSeconds(5));
        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([2]), CancellationToken.None);

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(2);
    }

    [Fact]
    public async Task Repeated_connects_do_not_extend_the_checked_record_fresh_time()
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"Repeated connections do not revalidate the provider metadata.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/v2/sandboxes/{{{E2BRig.SandboxId}}}/connect","body":{"sandboxID":"{{{E2BRig.SandboxId}}}","envdAccessToken":"fixture-envd-token","envdVersion":"0.10.2"}},
                {"method":"POST","path":"/files","body":{}}
              ]
            }
            """);
        var time = new FakeTimeProvider();
        var rig = E2BRig.Start(fixture, time: time);

        await rig.Subject.Provider.Resume(E2BRig.Handle(), TimeSpan.FromMinutes(2), CancellationToken.None);
        time.Advance(TimeSpan.FromSeconds(4));
        await rig.Subject.Provider.Resume(E2BRig.Handle(), TimeSpan.FromMinutes(2), CancellationToken.None);
        time.Advance(TimeSpan.FromSeconds(1));
        await rig.Subject.Provider.WriteFile(
            E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1]), CancellationToken.None);

        rig.Handler.Requests.Count(request => request.Method == HttpMethod.Get).Should().Be(2);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Invalidation_fences_an_in_flight_check_or_resume_state_refresh(bool checkIsInFlight)
    {
        var handler = new InvalidationRaceHandler(checkIsInFlight);
        var provider = E2BRig.Provider(new FixtureHttpClientFactory(handler));
        var target = E2BRig.Handle();
        Task pending;

        if (checkIsInFlight)
        {
            pending = provider.WriteFile(
                target,
                "/home/user/probe/data.bin",
                new MemoryStream([1]),
                CancellationToken.None);
        }
        else
        {
            pending = provider.Resume(target, TimeSpan.FromMinutes(2), CancellationToken.None);
        }

        await handler.Started.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        var invalidated = checkIsInFlight
            ? target
            : target with { ProviderSandboxId = "unrelated-sandbox" };
        await provider.Destroy(invalidated, CancellationToken.None);
        handler.Release.TrySetResult();
        await pending;

        if (checkIsInFlight)
        {
            await provider.WriteFile(
                target,
                "/home/user/probe/data.bin",
                new MemoryStream([2]),
                CancellationToken.None);

            handler.ApiGets.Should().Be(3);
        }
        else
        {
            var failure = await FluentActions.Awaiting(() => provider.ListFiles(
                    target,
                    "/home/user",
                    CancellationToken.None))
                .Should().ThrowAsync<SandboxProviderException>();

            failure.Which.Failure.Should().Be(SandboxFailure.NotRunning);
            handler.DaemonCalls.Should().Be(0);
        }
    }

    [Fact]
    public async Task A_read_stream_failure_forgets_the_checked_record_and_disposes_the_provider_stream()
    {
        var handler = new ReadFailureHandler();
        var provider = E2BRig.Provider(new FixtureHttpClientFactory(handler));
        var stream = await provider.ReadFile(E2BRig.Handle(), "/home/user/probe/data.bin", CancellationToken.None);
        var buffer = new byte[1];

        (await stream.ReadAsync(buffer, TestContext.Current.CancellationToken)).Should().Be(1);
        await FluentActions.Awaiting(async () => await stream.ReadAsync(buffer, TestContext.Current.CancellationToken))
            .Should().ThrowAsync<IOException>();
        await stream.DisposeAsync();

        handler.Body.Disposed.Should().BeTrue();

        await provider.WriteFile(
            E2BRig.Handle(),
            "/home/user/probe/data.bin",
            new MemoryStream([1]),
            CancellationToken.None);

        handler.ApiGets.Should().Be(2);
    }

    [Theory]
    [InlineData(200, false)]
    [InlineData(201, true)]
    public async Task Resume_reports_whether_connect_resumed_a_paused_sandbox(int status, bool expected)
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"Connect uses its documented status to distinguish extension from resume.",
              "exchanges":[
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/v2/sandboxes/{{{E2BRig.SandboxId}}}/connect","status":{{{status}}},"body":{"sandboxID":"{{{E2BRig.SandboxId}}}","envdAccessToken":"fixture-envd-token","envdVersion":"0.10.2"}}
              ]
            }
            """);
        var rig = E2BRig.Start(fixture);

        var resumed = await rig.Subject.Provider.Resume(E2BRig.Handle(), TimeSpan.FromMinutes(2), CancellationToken.None);

        resumed.WasPaused.Should().Be(expected);
    }

    [Fact]
    public void Checked_records_drop_the_oldest_after_one_thousand_twenty_four_entries()
    {
        var records = new CheckedRecords(new FakeTimeProvider());
        var handles = Enumerable.Range(0, 1025)
            .Select(index => new SandboxHandle($"sandbox-{index}", E2BRig.SpaceId, E2BRig.SharingGroupId, "token"))
            .ToList();

        foreach (var handle in handles)
        {
            records.Store(handle, ProviderSandboxState.Running, 0);
        }

        records.Get(handles[0]).State.Should().BeNull();
        records.Get(handles[^1]).State.Should().Be(ProviderSandboxState.Running);
    }

    [Fact]
    public async Task An_older_daemon_is_logged_once()
    {
        var fixture = RecordedFixture.Parse(
            $$$"""
            {
              "provenance":"hand-written",
              "note":"Creation and connection report the same older daemon.",
              "exchanges":[
                {"method":"POST","path":"/v2/sandboxes","status":201,"body":{"sandboxID":"{{{E2BRig.SandboxId}}}","envdAccessToken":"fixture-envd-token","envdVersion":"0.10.1"}},
                {"method":"GET","path":"/sandboxes/{{{E2BRig.SandboxId}}}","body":{{{Record("running")}}}},
                {"method":"POST","path":"/v2/sandboxes/{{{E2BRig.SandboxId}}}/connect","body":{"sandboxID":"{{{E2BRig.SandboxId}}}","envdAccessToken":"fixture-envd-token","envdVersion":"0.10.1"}}
              ]
            }
            """);
        var log = new CapturedLog();
        var rig = E2BRig.Start(fixture, logger: log);
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);

        await rig.Subject.Provider.Resume(handle, TimeSpan.FromMinutes(2), CancellationToken.None);

        log.Lines.Count(line => line.Contains("0.10.1", StringComparison.Ordinal)).Should().Be(1);
    }

    [Fact]
    public async Task A_command_is_one_connect_frame_with_the_token_the_user_and_the_deadline()
    {
        var rig = E2BRig.Start(SandboxScenarios.ExitsZero);
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);
        var command = new CommandRequest { Program = "/bin/ls", Arguments = ["-la", "; rm -rf /"], Timeout = TimeSpan.FromSeconds(9) };

        await foreach (var output in rig.Subject.Provider.Run(handle, command, CancellationToken.None))
        {
            output.Should().NotBeNull();
        }

        var start = rig.Handler.Requests.Single(request => request.Uri.AbsolutePath == "/process.Process/Start");
        start.Headers["X-Access-Token"].Should().Be("fixture-envd-token");
        start.Headers["Authorization"].Should().Be($"Basic {Convert.ToBase64String("user:"u8)}");
        start.Headers["Connect-Timeout-Ms"].Should().Be("9000");
        start.ContentHeaders["Content-Type"].Should().Be("application/connect+json");
        start.Bytes[0].Should().Be(0);
        BinaryPrimitives.ReadInt32BigEndian(start.Bytes.AsSpan(1)).Should().Be(start.Bytes.Length - 5);

        var body = JsonElement.Parse(start.Bytes.AsSpan(5));
        body.GetProperty("process").GetProperty("cmd").GetString().Should().Be("/bin/ls");
        body.GetProperty("process").GetProperty("args").EnumerateArray().Select(arg => arg.GetString())
            .Should().Equal("-la", "; rm -rf /");
        body.GetProperty("stdin").GetBoolean().Should().BeFalse();
    }

    [Fact]
    public async Task Stdin_goes_to_the_started_process_and_is_closed_before_waiting_for_exit()
    {
        var fixture = RecordedFixture.Load("e2b", SandboxScenarios.ExitsZero);
        var inputReplies = RecordedFixture.Parse(
            """
            {
              "provenance":"synthetic",
              "note":"Unary Connect responses for SendInput and CloseStdin.",
              "exchanges":[
                {"method":"POST","path":"/process.Process/SendInput","body":{}},
                {"method":"POST","path":"/process.Process/CloseStdin","body":{}}
              ]
            }
            """);
        var rig = E2BRig.Start(new RecordedFixture
        {
            Provenance = inputReplies.Provenance,
            Note = inputReplies.Note,
            Exchanges = [.. fixture.Exchanges, .. inputReplies.Exchanges],
        });
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);
        var password = Guid.NewGuid().ToString("N");
        var command = new CommandRequest
        {
            Program = "xdotool",
            Arguments = ["type", "--file", "-"],
            StandardInput = Encoding.UTF8.GetBytes(password),
        };

        await foreach (var output in rig.Subject.Provider.Run(handle, command, CancellationToken.None))
        {
            output.Should().NotBeNull();
        }

        var requests = rig.Handler.Requests.TakeLast(3).ToList();
        requests.Select(request => request.Uri.AbsolutePath).Should().Equal(
            "/process.Process/Start", "/process.Process/SendInput", "/process.Process/CloseStdin");
        var start = JsonElement.Parse(requests[0].Bytes.AsSpan(5));
        start.GetProperty("stdin").GetBoolean().Should().BeTrue();
        start.GetRawText().Should().NotContain(password);
        var written = requests[1].Json;
        written.GetProperty("process").GetProperty("pid").GetInt32().Should().Be(1541);
        Encoding.UTF8.GetString(written.GetProperty("input").GetProperty("stdin").GetBytesFromBase64()).Should().Be(password);
        requests[2].Json.GetProperty("process").GetProperty("pid").GetInt32().Should().Be(1541);
    }

    [Fact]
    public async Task A_cancelled_command_is_killed_by_pid()
    {
        var rig = E2BRig.Start(SandboxScenarios.KillsOnCancel);
        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, CancellationToken.None);
        using var cancel = new CancellationTokenSource();

        var running = async () =>
        {
            await foreach (var output in rig.Subject.Provider.Run(handle, SandboxProviderConformance.LongSleep, cancel.Token))
            {
                await cancel.CancelAsync();
            }
        };

        await running.Should().ThrowAsync<OperationCanceledException>();
        var signal = rig.Handler.Requests.Single(request => request.Uri.AbsolutePath == "/process.Process/SendSignal");
        signal.Json.GetProperty("process").GetProperty("pid").GetInt32().Should().Be(1543);
        signal.Json.GetProperty("signal").GetString().Should().Be("SIGNAL_SIGKILL");
        signal.Headers["X-Access-Token"].Should().Be("fixture-envd-token");
    }

    [Theory]
    [InlineData("evil.example.com/x")]
    [InlineData("UPPER")]
    [InlineData("")]
    public async Task A_handle_whose_id_is_not_an_e2b_id_is_refused_before_any_request(string sandboxId)
    {
        var rig = E2BRig.Start(SandboxScenarios.CreatesWithMetadata);

        var failure = await FluentActions
            .Awaiting(() => rig.Subject.Provider.ListFiles(E2BRig.Handle() with { ProviderSandboxId = sandboxId }, "/", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.HandleMismatch);
        rig.Handler.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_paused_sandbox_is_not_entered()
    {
        var fixture = RecordedFixture.Load("e2b", SandboxScenarios.PausesAndResumes);
        var onlyPaused = E2BRig.Start(new RecordedFixture
        {
            Provenance = fixture.Provenance,
            Note = fixture.Note,
            Exchanges = [.. fixture.Exchanges.Where(exchange => exchange.Body.Contains("\"state\":\"paused\""))],
        });

        var failure = await FluentActions
            .Awaiting(() => onlyPaused.Subject.Provider.ListFiles(E2BRig.Handle(), "/home/user", CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.NotRunning);
        onlyPaused.Handler.Requests.Should().ContainSingle().Which.Method.Should().Be(HttpMethod.Get);
    }

    [Fact]
    public async Task No_key_means_no_request()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("e2b", SandboxScenarios.CreatesWithMetadata));
        var provider = new E2BSandboxProvider(
            new FixtureHttpClientFactory(handler),
            Options.Create(new E2BOptions()),
            TimeProvider.System,
            NullLogger<E2BSandboxProvider>.Instance);

        var failure = await FluentActions.Awaiting(() => provider.Create(E2BRig.Spec(), CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.InvalidKey);
        handler.Requests.Should().BeEmpty();
    }

    [Fact]
    public void Public_registration_resolves_the_provider()
    {
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddE2BSandboxProvider(options => options.ApiKey = TestKeys.Generate());
        using var provider = services.BuildServiceProvider(new ServiceProviderOptions { ValidateOnBuild = true, ValidateScopes = true });

        provider.GetRequiredService<ISandboxProvider>().Kind.Should().Be("e2b");
    }

    #endregion

    #region Capabilities

    [Fact]
    public void E2B_claims_a_desktop_all_three_networks_and_a_hard_boundary()
    {
        var capabilities = E2BRig.Start(SandboxScenarios.ReportsWhatItCanDo).Subject.Provider.Capabilities;

        capabilities.Desktop.Should().BeTrue("a desktop template is set by default");
        capabilities.Networks.Should().BeEquivalentTo([NetworkAccess.Off, NetworkAccess.Allowlist, NetworkAccess.Open]);
        capabilities.PauseKeepsProcesses.Should().BeTrue();
        capabilities.HardBoundary.Should().BeTrue();
        E2BSandboxProvider.HardBoundary.Should().Be(capabilities.HardBoundary, "registration reads the constant before any provider exists");
    }

    [Fact]
    public async Task A_desktop_is_refused_when_no_desktop_template_is_set()
    {
        var rig = E2BRig.Start(SandboxScenarios.RefusesWhatItDoesNotClaim, options => options.DesktopTemplate = string.Empty);

        var create = () => rig.Subject.Provider.Create(rig.Subject.Spec with { Desktop = true }, CancellationToken.None);

        rig.Subject.Provider.Capabilities.Desktop.Should().BeFalse();
        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        rig.Handler.Requests.Should().BeEmpty("nothing is asked of the provider for a sandbox it cannot make");
    }

    #endregion

    #region Failure Words

    [Fact]
    public async Task A_pause_that_meets_a_conflict_succeeds_when_the_sandbox_is_paused()
    {
        var rig = RigForARacingPause(Record("running"), Record("paused"));

        await rig.Subject.Provider.Pause(E2BRig.Handle(), CancellationToken.None);

        (await rig.Subject.Provider.Describe(E2BRig.Handle(), CancellationToken.None)).State.Should().Be(ProviderSandboxState.Paused);
    }

    [Fact]
    public async Task A_pause_that_meets_a_conflict_fails_when_the_sandbox_is_not_paused()
    {
        var rig = RigForARacingPause(Record("running"), Record("running"));

        var failure = await FluentActions.Awaiting(() => rig.Subject.Provider.Pause(E2BRig.Handle(), CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.Conflict);
        failure.Which.RetryAfter.Should().Be(TimeSpan.FromSeconds(30));
    }

    [Fact]
    public void A_desktop_starts_from_the_small_template_unless_the_operator_names_the_large_one()
    {
        var options = new E2BOptions();

        options.DesktopTemplate.Should().Be(E2BOptions.SmallDesktopTemplate);
        E2BOptions.SmallDesktopTemplate.Should().NotBe(E2BOptions.LargeDesktopTemplate);
    }

    [Fact]
    public async Task A_missing_small_desktop_template_says_how_to_build_it()
    {
        var rig = E2BRig.Start(MissingTemplate());

        var create = () => rig.Subject.Provider.Create(rig.Subject.Spec with { Desktop = true }, CancellationToken.None);

        var failure = await create.Should().ThrowAsync<SandboxProviderException>();
        failure.Which.Failure.Should().Be(SandboxFailure.NotSupported);
        failure.Which.Message.Should().Contain("scripts/e2b-build-desktop-template.py").And.Contain(E2BOptions.LargeDesktopTemplate);
    }

    [Fact]
    public async Task A_missing_named_template_points_at_the_settings()
    {
        var rig = E2BRig.Start(MissingTemplate(), options => options.DesktopTemplate = "my-desktop");

        var create = () => rig.Subject.Provider.Create(rig.Subject.Spec with { Desktop = true }, CancellationToken.None);

        var failure = await create.Should().ThrowAsync<SandboxProviderException>();
        failure.Which.Failure.Should().Be(SandboxFailure.NotSupported);
        failure.Which.Message.Should().Contain("my-desktop").And.NotContain("e2b-build-desktop-template");
    }

    [Fact]
    public async Task A_creation_answered_with_an_unreadable_id_is_logged()
    {
        var fixture = new RecordedFixture
        {
            Provenance = "hand-written",
            Note = "A creation answered with an id that is not an E2B id, written from the adapter's id rule.",
            Exchanges =
            [
                new RecordedExchange
                {
                    Method = "POST",
                    Path = "/v2/sandboxes",
                    Status = 201,
                    Body = """{"sandboxID":"UPPER","envdAccessToken":"fixture-envd-token"}""",
                    Headers = new Dictionary<string, string>(),
                    ContentType = "application/json",
                },
            ],
        };
        var log = new CapturedLog();
        var provider = new E2BSandboxProvider(
            new FixtureHttpClientFactory(new RecordedHandler(fixture)),
            Options.Create(new E2BOptions { ApiKey = TestKeys.Generate(), Domain = E2BRig.Domain }),
            TimeProvider.System,
            log);

        var failure = await FluentActions.Awaiting(() => provider.Create(E2BRig.Spec(), CancellationToken.None))
            .Should().ThrowAsync<SandboxProviderException>();

        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
        log.Lines.Should().ContainSingle().Which.Should().Contain("does not read").And.NotContain("UPPER");
    }

    #endregion

    #region Upload Timing

    [Fact]
    public async Task An_upload_that_keeps_moving_past_one_minute_succeeds()
    {
        var start = new DateTimeOffset(2026, 11, 21, 9, 0, 0, TimeSpan.Zero);
        var time = new FakeTimeProvider(start);
        var source = new TickStream(new byte[81_920 * 8], time, TimeSpan.FromSeconds(20));
        var handler = new UploadHandler(Drain, Ok);
        var client = UploadClient(handler, time);

        await client.WriteFile(E2BRig.Handle(), "/home/user/probe/data.bin", source, CancellationToken.None);

        handler.ContentLength.Should().Be(81_920 * 8);
        time.GetUtcNow().Should().BeAfter(start.AddMinutes(2));
    }

    [Fact]
    public async Task An_upload_that_stalls_is_given_up_after_the_idle_time()
    {
        var time = new FakeTimeProvider();
        var path = "/home/user/probe/stalled.bin";
        var token = E2BRig.Handle().AccessToken;
        var log = new CapturedLog();
        var handler = new UploadHandler(Drain, Ok);
        var client = UploadClient(handler, time, log);
        var write = client.WriteFile(E2BRig.Handle(), path, new StalledStream(), CancellationToken.None);
        await handler.Started.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        time.Advance(TimeSpan.FromSeconds(31));

        var failure = await FluentActions.Awaiting(() => write).Should().ThrowAsync<SandboxProviderException>();
        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
        log.Lines.Should().Contain(line => line.Contains(handler.Host!, StringComparison.Ordinal));
        log.Lines.Should().OnlyContain(line => !line.Contains(path, StringComparison.Ordinal) && !line.Contains(token, StringComparison.Ordinal));
    }

    [Fact]
    public async Task An_upload_whose_answer_never_starts_is_given_up_a_minute_after_the_last_byte()
    {
        var time = new FakeTimeProvider();
        var handler = new UploadHandler(Drain, async cancellation =>
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellation);
            return new HttpResponseMessage(HttpStatusCode.OK);
        });
        var client = UploadClient(handler, time);
        var write = client.WriteFile(E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1, 2, 3]), CancellationToken.None);
        await handler.BodyRead.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        time.Advance(TimeSpan.FromSeconds(61));

        var failure = await FluentActions.Awaiting(() => write).Should().ThrowAsync<SandboxProviderException>();
        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
    }

    [Fact]
    public async Task An_upload_can_wait_almost_a_minute_for_its_answer()
    {
        var time = new FakeTimeProvider();
        var answer = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var handler = new UploadHandler(Drain, async cancellation =>
        {
            await answer.Task.WaitAsync(cancellation);
            return new HttpResponseMessage(HttpStatusCode.OK);
        });
        var client = UploadClient(handler, time);
        var write = client.WriteFile(E2BRig.Handle(), "/home/user/probe/data.bin", new MemoryStream([1, 2, 3]), CancellationToken.None);
        await handler.BodyRead.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        time.Advance(TimeSpan.FromSeconds(59));

        answer.TrySetResult();
        await write;
    }

    [Fact]
    public async Task An_upload_ends_at_its_ceiling()
    {
        var time = new FakeTimeProvider();
        var handler = new UploadHandler(Drain, Ok);
        var client = UploadClient(handler, time);
        var write = client.WriteFile(E2BRig.Handle(), "/home/user/probe/data.bin", new EndlessStream(), CancellationToken.None);
        await handler.Started.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        time.Advance(TimeSpan.FromMinutes(31));

        var failure = await FluentActions.Awaiting(() => write).Should().ThrowAsync<SandboxProviderException>();
        failure.Which.Failure.Should().Be(SandboxFailure.Unavailable);
    }

    [Fact]
    public async Task A_cancelled_upload_is_cancelled_not_failed()
    {
        var time = new FakeTimeProvider();
        var handler = new UploadHandler(Drain, Ok);
        var client = UploadClient(handler, time);
        using var caller = new CancellationTokenSource();
        var write = client.WriteFile(E2BRig.Handle(), "/home/user/probe/data.bin", new StalledStream(), caller.Token);
        await handler.Started.Task.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);

        await caller.CancelAsync();

        await FluentActions.Awaiting(() => write).Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion

    #region Protocol Fixtures

    private static EnvdClient UploadClient(HttpMessageHandler handler, TimeProvider time, ILogger? logger = null) =>
        new(new FixtureHttpClientFactory(handler), new E2BOptions { Domain = E2BRig.Domain }, time, logger ?? NullLogger.Instance);

    private static async Task Drain(Stream body, CancellationToken cancellationToken)
    {
        var buffer = new byte[8192];

        while (await body.ReadAsync(buffer, cancellationToken) > 0)
        {
        }
    }

    private static Task<HttpResponseMessage> Ok(CancellationToken _) =>
        Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK));

    /// <summary>Reads the upload under the test's control and records what it was sent.</summary>
    private sealed class UploadHandler(
        Func<Stream, CancellationToken, Task> read,
        Func<CancellationToken, Task<HttpResponseMessage>> answer) : HttpMessageHandler
    {
        #region Properties

        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource BodyRead { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public string? Host { get; private set; }

        public long? ContentLength { get; private set; }

        #endregion

        #region Interface Implementations

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Started.TrySetResult();
            Host = request.RequestUri!.Host;
            ContentLength = request.Content!.Headers.ContentLength;
            var body = await request.Content.ReadAsStreamAsync(cancellationToken);
            await read(body, cancellationToken);
            BodyRead.TrySetResult();
            return await answer(cancellationToken);
        }

        #endregion
    }

    /// <summary>Moves the clock on each piece, so many slow pieces cover more than a minute.</summary>
    private sealed class TickStream(byte[] bytes, FakeTimeProvider time, TimeSpan step) : Stream
    {
        #region Private Fields

        private long position;

        #endregion

        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => true;

        public override bool CanWrite => false;

        public override long Length => bytes.Length;

        public override long Position { get => position; set => position = value; }

        #endregion

        #region Public Methods

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            time.Advance(step);
            var size = (int)Math.Min(count, bytes.Length - position);

            if (size <= 0)
            {
                return 0;
            }

            bytes.AsMemory((int)position, size).CopyTo(buffer.AsMemory(offset, size));
            position += size;
            return size;
        }

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            time.Advance(step);
            var count = (int)Math.Min(buffer.Length, bytes.Length - position);

            if (count <= 0)
            {
                return ValueTask.FromResult(0);
            }

            bytes.AsMemory((int)position, count).CopyTo(buffer);
            position += count;
            return ValueTask.FromResult(count);
        }

        public override long Seek(long offset, SeekOrigin origin) =>
            position = origin switch
            {
                SeekOrigin.Begin => offset,
                SeekOrigin.Current => position + offset,
                _ => bytes.Length + offset,
            };

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        #endregion
    }

    /// <summary>A source that stops giving bytes, as a stalled link does.</summary>
    private sealed class StalledStream : Stream
    {
        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Public Methods

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            return 0;
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        #endregion
    }

    /// <summary>A source that always has another piece, so only the total limit ends the transfer.</summary>
    private sealed class EndlessStream : Stream
    {
        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Public Methods

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Task.Yield();
            buffer.Span.Fill(1);
            return buffer.Length;
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        #endregion
    }

    private static string Record(string state) =>
        new JsonObject
        {
            ["sandboxID"] = E2BRig.SandboxId,
            ["state"] = state,
            ["endAt"] = "2026-11-21T10:00:00Z",
            ["metadata"] = new JsonObject
            {
                [SandboxMetadata.Space] = E2BRig.SpaceId.ToString("D"),
                [SandboxMetadata.Group] = E2BRig.SharingGroupId.ToString("D"),
            },
        }.ToJsonString();

    private static E2BRigged RigForARacingPause(string before, string after) =>
        E2BRig.Start(new RecordedFixture
        {
            Provenance = "hand-written",
            Note = "A pause racing another call, written from E2B's documented pause answers.",
            Exchanges =
            [
                new RecordedExchange
                {
                    Method = "GET",
                    Path = $"/sandboxes/{E2BRig.SandboxId}",
                    Status = 200,
                    Body = before,
                    Headers = new Dictionary<string, string>(),
                    ContentType = "application/json",
                },
                new RecordedExchange
                {
                    Method = "POST",
                    Path = $"/sandboxes/{E2BRig.SandboxId}/pause",
                    Status = 409,
                    Body = """{"code":409,"message":"The sandbox changed state."}""",
                    Headers = new Dictionary<string, string> { ["Retry-After"] = "30" },
                    ContentType = "application/json",
                },
                new RecordedExchange
                {
                    Method = "GET",
                    Path = $"/sandboxes/{E2BRig.SandboxId}",
                    Status = 200,
                    Body = after,
                    Headers = new Dictionary<string, string>(),
                    ContentType = "application/json",
                },
            ],
        });

    private static RecordedFixture MissingTemplate() =>
        new()
        {
            Provenance = "hand-written",
            Note = "A creation naming a template the account does not have, written from E2B's documented not-found answer.",
            Exchanges =
            [
                new RecordedExchange
                {
                    Method = "POST",
                    Path = "/v2/sandboxes",
                    Status = 404,
                    Body = """{"code":404,"message":"template not found"}""",
                    Headers = new Dictionary<string, string>(),
                    ContentType = "application/json",
                },
            ],
        };

    private sealed class InvalidationRaceHandler(bool checkIsInFlight) : HttpMessageHandler
    {
        #region Properties

        public int ApiGets { get; private set; }

        public int DaemonCalls { get; private set; }

        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource Release { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Overrides

        protected override async Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            if (request.Method == HttpMethod.Get && request.RequestUri!.Host == "api.e2b.dev")
            {
                ApiGets++;

                if (checkIsInFlight && ApiGets == 1)
                {
                    Started.TrySetResult();
                    await Release.Task.WaitAsync(cancellationToken);
                    return Json(Record("running"));
                }

                if (request.RequestUri.AbsolutePath.Contains("unrelated", StringComparison.Ordinal)
                    || checkIsInFlight && ApiGets == 2)
                {
                    return Json("""{"code":404,"message":"gone"}""", HttpStatusCode.NotFound);
                }

                return Json(Record(checkIsInFlight ? "running" : "paused"));
            }

            if (request.RequestUri!.AbsolutePath.EndsWith("/connect", StringComparison.Ordinal))
            {
                Started.TrySetResult();
                await Release.Task.WaitAsync(cancellationToken);

                return Json(
                    $$$"""{"sandboxID":"{{{E2BRig.SandboxId}}}","envdAccessToken":"fixture-envd-token","envdVersion":"0.10.2"}""",
                    HttpStatusCode.Created);
            }

            DaemonCalls++;
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{}") };
        }

        #endregion
    }

    private sealed class ReadFailureHandler : HttpMessageHandler
    {
        #region Properties

        public int ApiGets { get; private set; }

        public FailingReadStream Body { get; } = new();

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            if (request.Method == HttpMethod.Get && request.RequestUri!.Host == "api.e2b.dev")
            {
                ApiGets++;
                return Task.FromResult(Json(Record("running")));
            }

            if (request.Method == HttpMethod.Get)
            {
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new StreamContent(Body),
                });
            }

            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{}") });
        }

        #endregion
    }

    private sealed class FailingReadStream : Stream
    {
        #region Private Fields

        private int reads;

        #endregion

        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public bool Disposed { get; private set; }

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Overrides

        public override int Read(byte[] buffer, int offset, int count) => Read(buffer.AsSpan(offset, count));

        public override int Read(Span<byte> buffer)
        {
            if (reads++ > 0)
            {
                throw new IOException("The test stream failed.");
            }

            buffer[0] = 42;
            return 1;
        }

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default) =>
            ValueTask.FromResult(Read(buffer.Span));

        public override void Flush() => throw new NotSupportedException();

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        protected override void Dispose(bool disposing)
        {
            Disposed = true;
            base.Dispose(disposing);
        }

        #endregion
    }

    private static HttpResponseMessage Json(string body, HttpStatusCode status = HttpStatusCode.OK) =>
        new(status) { Content = new StringContent(body, Encoding.UTF8, "application/json") };

    /// <summary>Keeps each formatted log line, so a test can say what did and did not reach it.</summary>
    private sealed class CapturedLog : ILogger<E2BSandboxProvider>
    {
        #region Private Fields

        private readonly ConcurrentQueue<string> lines = new();

        #endregion

        #region Properties

        public IReadOnlyList<string> Lines => [.. lines];

        #endregion

        #region Interface Implementations

        public IDisposable? BeginScope<TState>(TState state)
            where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            lines.Enqueue(formatter(state, exception));

        #endregion
    }

    private static MemoryStream Frames(params (byte Flags, string Json)[] frames)
    {
        var stream = new MemoryStream();

        foreach (var (flags, json) in frames)
        {
            var frame = ConnectEnvelope.Frame(Encoding.UTF8.GetBytes(json));
            frame[0] = flags;
            stream.Write(frame);
        }

        stream.Position = 0;

        return stream;
    }

    private static async Task<List<JsonElement>> ReadAll(Stream stream)
    {
        List<JsonElement> messages = [];

        await foreach (var message in ConnectEnvelope.Read(stream, CancellationToken.None))
        {
            messages.Add(message);
        }

        return messages;
    }

    /// <summary>Hands out one byte per read, so every frame crosses read boundaries.</summary>
    private sealed class TrickleStream(Stream inner) : Stream
    {
        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Public Methods

        public override void Flush() => throw new NotSupportedException();

        public override int Read(byte[] buffer, int offset, int count) => inner.Read(buffer, offset, Math.Min(count, 1));

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            inner.ReadAsync(buffer[..Math.Min(buffer.Length, 1)], cancellationToken);

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        #endregion
    }

    #endregion
}
