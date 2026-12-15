namespace Drover.Server.Tests;

/// <summary>The matrix itself: it names every rule once, and states what each preset sets.</summary>
public sealed class PolicyMatrixCoverageTests
{
    #region Public Methods

    [Fact]
    public void Every_rule_of_the_policy_has_a_row_in_the_matrix()
    {
        var rules = typeof(DeploymentPolicy)
            .GetProperties(BindingFlags.Public | BindingFlags.Instance)
            .Select(property => property.Name);

        PolicyMatrix.Rows.Select(row => row.Rule).Should().BeEquivalentTo(rules);
    }

    [Fact]
    public void The_matrix_states_what_the_two_presets_really_set()
    {
        foreach (var rule in DeploymentPolicy.Rules)
        {
            var row = PolicyMatrix.Rows.Single(candidate => candidate.Rule == rule.Name);

            rule.ReadText(DeploymentPolicy.SelfHosted).Should().Be(row.SelfHosted, $"{rule.Name} under self_hosted");
            rule.ReadText(DeploymentPolicy.Hosted).Should().Be(row.Hosted, $"{rule.Name} under hosted");
        }
    }

    #endregion
}

/// <summary>
/// The server started under one preset, asked each question the preset answers. The two subclasses run every test
/// once per preset, and each test reads what to expect from <see cref="PolicyMatrix"/>.
/// </summary>
public abstract class PolicyMatrixTests(PostgresServer postgres, string preset) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly FakeModelSignIn plan = new(FakeModelSignIn.PlanKind);

    private readonly FakeModelSignIn open = new(FakeModelSignIn.OpenKind, isPersonalPlan: false);

    private readonly List<Uri> xaiCalls = [];

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings
    {
        get
        {
            var settings = new Dictionary<string, string?>(base.Settings)
            {
                ["DROVER_POLICY"] = preset,
                [$"{PoeSignInOptions.Section}:ClientId"] = "poe-test-client",
            };

            foreach (var (key, value) in preset == DeploymentPolicy.HostedName ? KeyRingCertificate.Settings : [])
            {
                settings[key] = value;
            }

            return settings;
        }
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_status_endpoint_lists_the_preset_and_every_rule_with_its_setting()
    {
        var client = await SignedInClient();

        var status = await (await client.Get("/api/status")).Content.ReadFromJsonAsync<PolicyStatus>(Token);

        status!.Preset.Should().Be(preset);
        status.Rules.Select(rule => (rule.Rule, rule.Setting))
            .Should().BeEquivalentTo(PolicyMatrix.Rows.Select(row => (row.Rule, ListedSetting(row))));
        status.Rules.Should().OnlyContain(rule => rule.EnforcedBy != string.Empty);
    }

    [Fact]
    public async Task The_status_endpoint_needs_a_signed_in_person()
    {
        var client = NewClient();

        var response = await client.Get("/api/status");

        response.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    [Fact]
    public void MaxGeneratedLookOptions_is_a_hosted_preset_rule()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxGeneratedLookOptions.Should().Be(
            int.Parse(Setting(nameof(DeploymentPolicy.MaxGeneratedLookOptions)), CultureInfo.InvariantCulture));
        if (preset == DeploymentPolicy.HostedName)
        {
            rules.MaxGeneratedLookOptions.Should().Be(4);
        }
    }

    [Fact]
    public void MaxLookFramesPerState_is_a_hosted_preset_rule()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxLookFramesPerState.Should().Be(
            int.Parse(Setting(nameof(DeploymentPolicy.MaxLookFramesPerState)), CultureInfo.InvariantCulture));
        if (preset == DeploymentPolicy.HostedName)
        {
            rules.MaxLookFramesPerState.Should().Be(DeploymentPolicy.HostedMaxLookFramesPerState);
        }
    }

    [Fact]
    public void MaxLookFrameEdgePixels_is_a_hosted_preset_rule()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxLookFrameEdgePixels.Should().Be(
            int.Parse(Setting(nameof(DeploymentPolicy.MaxLookFrameEdgePixels)), CultureInfo.InvariantCulture));
        if (preset == DeploymentPolicy.HostedName)
        {
            rules.MaxLookFrameEdgePixels.Should().Be(DeploymentPolicy.HostedMaxLookFrameEdgePixels);
        }
    }

    [Fact]
    public async Task AllowPrivateAddresses_decides_whether_an_outbound_client_may_reach_a_private_address()
    {
        using var target = new TestWebServer(_ => TestWebServer.Ok("reached"));
        var http = Services.GetRequiredService<IHttpClientFactory>().CreateClient();
        var attempt = async () =>
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, $"http://127.0.0.1:{target.Port}/")
                .ForSpace(new EffectivePolicy(AllowPrivateAddresses: true, AutoLoadRemoteImages: false));
            using var response = await http.SendAsync(request, Token);
            return await response.Content.ReadAsStringAsync(Token);
        };

        if (Setting(nameof(DeploymentPolicy.AllowPrivateAddresses)) == "true")
        {
            (await attempt()).Should().Be("reached");
        }
        else
        {
            await attempt.Should().ThrowAsync<OutboundBlockedException>().WithMessage("*does not allow requests to private addresses*");
            target.Requests.Should().Be(0);
        }
    }

    [Fact]
    public async Task AllowPrivateAddresses_decides_whether_the_named_providers_on_this_network_are_offered()
    {
        var client = await SignedInClient();

        var kinds = await (await client.Get("/api/model-provider-kinds")).Content.ReadFromJsonAsync<List<ModelProviderKindResponse>>(Token);
        var listed = kinds!.Single(kind => kind.Kind == ModelConnectionKinds.Compatible).NamedProviders;

        listed.Any(row => row.Local).Should().Be(Setting(nameof(DeploymentPolicy.AllowPrivateAddresses)) == "true");
        listed.Should().NotBeEmpty();
    }

    [Fact]
    public async Task RequireSetupCode_decides_whether_first_run_setup_needs_the_code()
    {
        var required = Setting(nameof(DeploymentPolicy.RequireSetupCode)) == "true";
        var local = NewClient("127.0.0.1");

        var status = await (await local.Get("/api/setup")).Content.ReadFromJsonAsync<SetupStatus>(Token);
        var withoutCode = await local.Post("/api/setup", new SetupRequest("o@example.test", "Owner", NewPassword(), null));
        var withCode = await local.Post(
            "/api/setup",
            new SetupRequest("o@example.test", "Owner", NewPassword(), Services.GetRequiredService<SetupCode>().Display));

        status!.RequiresCode.Should().Be(required);
        withoutCode.StatusCode.Should().Be(required ? HttpStatusCode.Forbidden : HttpStatusCode.Created);
        withCode.StatusCode.Should().Be(required ? HttpStatusCode.Created : HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task OpenRegistration_is_off_in_both_presets_until_the_operator_turns_it_on()
    {
        var beforeSetup = NewClient("127.0.0.1");
        var statusBefore = await beforeSetup.Get("/api/register");
        var client = await SignedInClient();

        var status = await client.Get("/api/register");
        var attempt = await client.Post("/api/register", new RegisterRequest("new@example.test", "New", NewPassword(), "any"));

        Setting(nameof(DeploymentPolicy.OpenRegistration)).Should().Be("false");
        statusBefore.StatusCode.Should().Be(HttpStatusCode.NotFound);
        status.StatusCode.Should().Be(HttpStatusCode.NotFound);
        attempt.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task KeyRingProtection_decides_whether_the_stored_keys_are_encrypted_with_a_certificate()
    {
        var (_, _, userId, spaceId) = await SeedPerson("keyed");
        await SeedSecret(spaceId, userId, "a-secret-for-the-key-ring-test");
        var keys = Directory.GetFiles(KeyRingPath, "key-*.xml").Select(File.ReadAllText).ToList();

        keys.Should().NotBeEmpty();

        if (Setting(nameof(DeploymentPolicy.KeyRingProtection)) == nameof(KeyRingProtection.CertificateOrKeyService))
        {
            keys.Should().OnlyContain(key => key.Contains("<encryptedSecret", StringComparison.Ordinal)
                && !key.Contains("<masterKey", StringComparison.Ordinal));
        }
        else
        {
            keys.Should().OnlyContain(key => key.Contains("<masterKey", StringComparison.Ordinal));
        }
    }

    [Fact]
    public async Task SpaceAdminsSeeServerStatus_decides_whether_a_space_owner_sees_the_server_rows()
    {
        var (email, password, _, spaceId) = await SeedPerson("statusowner");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var report = (await (await client.Get($"/api/spaces/{spaceId}/status")).Content.ReadFromJsonAsync<StatusReport>(Token))!;

        var shown = Setting(nameof(DeploymentPolicy.SpaceAdminsSeeServerStatus)) == "true";
        report.ServerRowsShown.Should().Be(shown);
        report.Rows.Any(row => row.Area == "server").Should().Be(shown);
    }

    [Fact]
    public async Task AllowWrittenRulePatterns_decides_whether_a_rule_may_look_for_text_with_a_written_pattern()
    {
        var (email, password, _, spaceId) = await SeedPerson("ruleowner");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        // The answer is the server's, the same for every bot, so no bot has to exist to ask.
        var options = (await (await client.Get($"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/rules/options")).Content.ReadFromJsonAsync<BotRuleOptions>(Token))!;

        options.WrittenPatterns.Should().Be(Setting(nameof(DeploymentPolicy.AllowWrittenRulePatterns)) == "true");
    }

    [Fact]
    public async Task The_judged_rule_rules_decide_whether_a_sentence_may_be_saved_and_bound_every_check()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;
        var (client, schedules) = await SignedInClientWithBot();
        var bot = schedules[..schedules.LastIndexOf('/')];

        var saved = await client.Post($"{bot}/rules", new BotRuleBody("Ask before mail", true, "before_tool", "ask", [new("judged") { Statement = "Always ask me before sending an email." }]));

        rules.MaxJudgedRuleSeconds.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxJudgedRuleSeconds)));
        rules.MaxJudgedChecksPerRun.Should().Be(Limit(nameof(DeploymentPolicy.MaxJudgedChecksPerRun)));

        if (Setting(nameof(DeploymentPolicy.AllowJudgedRules)) == "true")
        {
            saved.StatusCode.Should().Be(HttpStatusCode.Created, await saved.Content.ReadAsStringAsync(Token));
        }
        else
        {
            saved.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await saved.Content.ReadAsStringAsync(Token)).Should().Contain(nameof(DeploymentPolicy.AllowJudgedRules), "the message names the rule an operator would change");
        }
    }

    [Fact]
    public async Task A_rule_for_all_bots_cannot_use_what_the_deployment_rules_turn_off()
    {
        var (email, password, _, spaceId) = await SeedPerson("spacerules");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var pattern = await client.Post($"/api/spaces/{spaceId}/rules", new BotRuleBody("No order numbers", true, "before_reply", "block", [new("text_matches") { Pattern = @"ORD-\d+" }]));
        var sentence = await client.Post($"/api/spaces/{spaceId}/rules", new BotRuleBody("Ask before mail", true, "before_tool", "ask", [new("tool_kind") { ToolKinds = ["write"] }, new("judged") { Statement = "Always ask me before sending an email." }]));

        pattern.StatusCode.Should().Be(Setting(nameof(DeploymentPolicy.AllowWrittenRulePatterns)) == "true" ? HttpStatusCode.Created : HttpStatusCode.BadRequest, await pattern.Content.ReadAsStringAsync(Token));
        sentence.StatusCode.Should().Be(Setting(nameof(DeploymentPolicy.AllowJudgedRules)) == "true" ? HttpStatusCode.Created : HttpStatusCode.BadRequest, await sentence.Content.ReadAsStringAsync(Token));
    }

    [Fact]
    public async Task DecisionModelKinds_decides_which_decision_models_a_space_may_connect()
    {
        var (email, password, _, spaceId) = await SeedPerson("decisions");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var state = (await (await client.Get($"/api/spaces/{spaceId}/decision-model")).Content.ReadFromJsonAsync<DecisionModelState>(Token))!;
        var set = await client.Put(
            $"/api/spaces/{spaceId}/decision-model",
            new SetDecisionModelRequest("systemone_compatible", "https://judge.example.test/api/systemone", null, "judge-1", null));

        if (Setting(nameof(DeploymentPolicy.DecisionModelKinds)) == "All")
        {
            state.Kinds.Select(kind => kind.Kind).Should().Contain("systemone_compatible");
            set.StatusCode.Should().Be(HttpStatusCode.OK, await set.Content.ReadAsStringAsync(Token));
        }
        else
        {
            state.Kinds.Should().BeEmpty("the operator has listed no kind");
            set.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await set.Content.ReadAsStringAsync(Token)).Should().Contain(nameof(DeploymentPolicy.DecisionModelKinds), "the message names the rule an operator would change");
        }
    }

    [Fact]
    public async Task The_sandbox_rules_decide_what_the_bot_editor_offers_and_what_a_bot_may_save()
    {
        var (email, password, _, spaceId) = await SeedPerson("sandboxrules");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var options = (await (await client.Get($"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/sandbox/options")).Content.ReadFromJsonAsync<BotSandboxOptions>(Token))!;

        options.OpenNetwork.Should().Be(Setting(nameof(DeploymentPolicy.AllowOpenSandboxNetwork)) == "true");
        options.Desktop.Should().Be(Setting(nameof(DeploymentPolicy.AllowDesktopSandboxes)) == "true");
        options.MaxIdleMinutes.Should().Be(int.Parse(Setting(nameof(DeploymentPolicy.MaxSandboxIdleMinutes)), CultureInfo.InvariantCulture));
        options.MaxCpu.Should().Be(Setting(nameof(DeploymentPolicy.MaxSandboxCpu)) == "No limit" ? null : int.Parse(Setting(nameof(DeploymentPolicy.MaxSandboxCpu)), CultureInfo.InvariantCulture));
        options.MaxMemoryMb.Should().Be(Setting(nameof(DeploymentPolicy.MaxSandboxMemoryMb)) == "No limit" ? null : int.Parse(Setting(nameof(DeploymentPolicy.MaxSandboxMemoryMb)), CultureInfo.InvariantCulture));
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;
        rules.MaxSandboxCommandSeconds.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxSandboxCommandSeconds)));
        rules.MaxSandboxFileBytes.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxSandboxFileBytes)));
    }

    [Fact]
    public void The_conversation_summary_rules_decide_whether_summaries_are_written_and_how_long_one_may_take()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.AllowConversationSummaries.Should().Be(Setting(nameof(DeploymentPolicy.AllowConversationSummaries)) == "true");
        rules.MaxConversationSummarySeconds.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxConversationSummarySeconds)));
    }

    [Fact]
    public void The_web_rules_decide_whether_the_web_tools_are_offered_and_bound_each_read()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.AllowWebTools.Should().Be(Setting(nameof(DeploymentPolicy.AllowWebTools)) == "true");
        rules.MaxWebPageBytes.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxWebPageBytes)));
        rules.MaxWebRequestSeconds.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxWebRequestSeconds)));
        Services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(WebTools.FetchName, "every server can read a page")
            .And.NotContain(WebTools.SearchName, "no search service is configured");
    }

    [Fact]
    public void AllowMemoryService_is_on_self_hosted_and_off_hosted()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;
        var expected = Setting(nameof(DeploymentPolicy.AllowMemoryService)) == "true";

        rules.AllowMemoryService.Should().Be(expected);

        if (!expected)
        {
            Services.GetServices<IMemoryProvider>().Should().BeEmpty("hosted servers never register a memory provider");
            Services.GetRequiredService<MemoryFeed>().IsActive.Should().BeFalse();
        }
    }

    [Fact]
    public void The_file_rules_bound_one_file_one_message_and_one_spaces_total()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxFileBytes.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxFileBytes)));
        rules.MaxFilesPerMessage.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxFilesPerMessage)));
        rules.MaxSpaceFileMegabytes.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxSpaceFileMegabytes)));
    }

    [Fact]
    public void The_voice_rules_bound_one_recording_one_read_aloud_and_one_call()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxVoiceRecordingBytes.Should().Be(Limit(nameof(DeploymentPolicy.MaxVoiceRecordingBytes)));
        rules.MaxReadAloudCharacters.Should().Be(Limit(nameof(DeploymentPolicy.MaxReadAloudCharacters)));
        rules.MaxCallMinutes.Should().Be(Limit(nameof(DeploymentPolicy.MaxCallMinutes)));
    }

    [Fact]
    public void The_phone_rules_bound_whether_a_bot_may_call_and_for_how_long()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.AllowLiveAvatars.Should().Be(Setting(nameof(DeploymentPolicy.AllowLiveAvatars)) == "true");
        rules.AllowPhoneCalls.Should().Be(Setting(nameof(DeploymentPolicy.AllowPhoneCalls)) == "true");
        rules.MaxPhoneCallMinutes.ToString(CultureInfo.InvariantCulture)
            .Should().Be(Setting(nameof(DeploymentPolicy.MaxPhoneCallMinutes)));
    }

    [Fact]
    public async Task MaxBotsPerSpace_is_the_cap_on_a_spaces_bots_where_the_space_sets_none_and_a_space_may_only_lower_it()
    {
        await using var scope = Services.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var cap = int.Parse(Setting(nameof(DeploymentPolicy.MaxBotsPerSpace)), CultureInfo.InvariantCulture);

        policies.MaxBots(new SpaceSettings()).Should().Be(cap);
        policies.MaxBots(new SpaceSettings { MaxBots = cap + 1 }).Should().Be(cap);
        policies.MaxBots(new SpaceSettings { MaxBots = 2 }).Should().Be(2);
    }

    [Fact]
    public async Task The_schedule_rules_decide_how_often_a_saved_schedule_may_repeat_and_how_many_a_space_may_hold()
    {
        var client = await SignedInClientWithBot();
        var floor = int.Parse(Setting(nameof(DeploymentPolicy.MinScheduleIntervalMinutes)), CultureInfo.InvariantCulture);
        var cap = int.Parse(Setting(nameof(DeploymentPolicy.MaxSchedulesPerSpace)), CultureInfo.InvariantCulture);
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        var everyFiveMinutes = await client.Client.Post(client.Schedules, new BotScheduleBody("*/5 * * * *", "UTC", "Check in.", "new_thread", true));
        var everyQuarterHour = await client.Client.Post(client.Schedules, new BotScheduleBody("*/15 * * * *", "UTC", "Check in.", "new_thread", true));

        rules.MaxSchedulesPerSpace.Should().Be(cap);
        everyQuarterHour.StatusCode.Should().Be(HttpStatusCode.Created, await everyQuarterHour.Content.ReadAsStringAsync(Token));

        if (floor > 5)
        {
            everyFiveMinutes.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await everyFiveMinutes.Content.ReadAsStringAsync(Token)).Should().Contain($"at most once every {floor} minutes");
        }
        else
        {
            everyFiveMinutes.StatusCode.Should().Be(HttpStatusCode.Created, await everyFiveMinutes.Content.ReadAsStringAsync(Token));
        }
    }

    [Fact]
    public async Task The_call_rules_decide_whether_a_routine_may_be_started_by_a_call_and_bound_each_call()
    {
        var client = await SignedInClientWithBot();
        var allowed = bool.Parse(Setting(nameof(DeploymentPolicy.AllowCallRoutines)));
        var maxBody = int.Parse(Setting(nameof(DeploymentPolicy.MaxCallBodyBytes)), CultureInfo.InvariantCulture);
        var maxCalls = int.Parse(Setting(nameof(DeploymentPolicy.MaxCallsPerRoutinePerHour)), CultureInfo.InvariantCulture);
        var dailyCap = int.Parse(Setting(nameof(DeploymentPolicy.MaxCallDeliveriesPerRoutinePerDay)), CultureInfo.InvariantCulture);

        var options = await client.Client.Get($"{client.Schedules}/options");
        var saved = await client.Client.Post(client.Schedules, new BotScheduleBody(null, null, "Read what came in.", "same_thread", true, "call"));
        var unknown = await NewOutsideClient().PostAsync($"/api/calls/{new string('k', 32)}", new StringContent("{}"), Token);

        (await options.Content.ReadFromJsonAsync<RoutineOptionsResponse>(Token)).Should().Be(new RoutineOptionsResponse(allowed, maxBody, maxCalls, dailyCap));
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);

        if (allowed)
        {
            saved.StatusCode.Should().Be(HttpStatusCode.Created, await saved.Content.ReadAsStringAsync(Token));
        }
        else
        {
            saved.StatusCode.Should().Be(HttpStatusCode.BadRequest);
            (await saved.Content.ReadAsStringAsync(Token)).Should().Contain(ScheduleService.CallRoutinesOff);

            // While calls are off a call is refused before its body is read: this one never ends.
            var endless = new Pipe();
            using var http = NewOutsideClient();
            using var waited = CancellationTokenSource.CreateLinkedTokenSource(Token);
            waited.CancelAfter(TimeSpan.FromSeconds(10));
            var unread = await http.PostAsync($"/api/calls/{new string('k', 32)}", new StreamContent(endless.Reader.AsStream()), waited.Token);
            unread.StatusCode.Should().Be(HttpStatusCode.NotFound);
            await endless.Writer.CompleteAsync();
        }
    }

    [Fact]
    public async Task The_delegation_budgets_are_each_a_ceiling_a_space_may_only_lower()
    {
        await using var scope = Services.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var ceilings = new DelegationLimits(
            int.Parse(Setting(nameof(DeploymentPolicy.MaxDelegationDepth)), CultureInfo.InvariantCulture),
            Limit(nameof(DeploymentPolicy.MaxRunsPerDelegationTree)),
            int.Parse(Setting(nameof(DeploymentPolicy.MaxDelegationTreeCostCents)), CultureInfo.InvariantCulture));

        policies.Delegation(new SpaceSettings()).Should().Be(ceilings);
        policies.Delegation(new SpaceSettings
        {
            MaxDelegationDepth = ceilings.MaxDepth + 1,
            MaxRunsPerDelegationTree = Above(ceilings.MaxRuns),
            MaxDelegationTreeCostCents = ceilings.MaxCostCents + 1,
        }).Should().Be(ceilings);
        policies.Delegation(new SpaceSettings { MaxDelegationDepth = 1, MaxRunsPerDelegationTree = 2, MaxDelegationTreeCostCents = 3 })
            .Should().Be(new DelegationLimits(1, 2, 3));
    }

    [Fact]
    public async Task The_limits_on_one_run_are_each_a_ceiling_a_space_and_then_a_bot_may_only_lower()
    {
        await using var scope = Services.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var ceilings = new RunCeilings(
            Limit(nameof(DeploymentPolicy.MaxStepsPerRun)),
            Limit(nameof(DeploymentPolicy.MaxTokensPerRun)),
            new DelegationLimits(1, Limit(nameof(DeploymentPolicy.MaxRunsPerDelegationTree)), 1).MaxHandoffs,
            Limit(nameof(DeploymentPolicy.MaxUnmeteredModelCallsPerRun)))
        {
            MaxJudgedChecks = Limit(nameof(DeploymentPolicy.MaxJudgedChecksPerRun)),
        };

        policies.Runs(new SpaceSettings()).Should().Be(ceilings);
        policies.Runs(new SpaceSettings
        {
            MaxStepsPerRun = int.MaxValue,
            MaxTokensPerRun = int.MaxValue,
            MaxUnmeteredModelCallsPerRun = ceilings.MaxUnmeteredModelCalls + 1,
            MaxJudgedChecksPerRun = int.MaxValue,
        }).Should().Be(ceilings);
        var space = policies.Runs(new SpaceSettings { MaxStepsPerRun = 10, MaxTokensPerRun = 1000, MaxRunsPerDelegationTree = 4, MaxUnmeteredModelCallsPerRun = 7, MaxJudgedChecksPerRun = 20 });
        space.Should().Be(new RunCeilings(10, 1000, 3, 7) { MaxJudgedChecks = 20 });
        space.NarrowedBy(new RunLimits { MaxSteps = 11, MaxTokens = 1001, MaxDelegations = 4, MaxJudgedChecks = 21 }).Should().Be(space, "a bot cannot raise what its space allows");
        space.NarrowedBy(new RunLimits { MaxSteps = 2, MaxTokens = 500, MaxDelegations = 0, MaxJudgedChecks = 5 }).Should().Be(new RunCeilings(2, 500, 0, 7) { MaxJudgedChecks = 5 });
    }

    [Fact]
    public async Task No_bot_default_loosens_the_sandbox_or_run_rules_and_a_locked_default_only_lowers_them()
    {
        var (email, password, _, spaceId) = await SeedPerson("defaults");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var route = $"/api/spaces/{spaceId}/bot-defaults";
        var plain = new BotDefaultsBody(null, null, false, true, null, "private", "off", false, true, null, null, null, true);
        var steps = Limit(nameof(DeploymentPolicy.MaxStepsPerRun));
        var tokens = Limit(nameof(DeploymentPolicy.MaxTokensPerRun));

        var offered = (await (await client.Get(route)).Content.ReadFromJsonAsync<SpaceBotDefaultsResponse>(Token))!;
        var open = await client.Put(route, new SetBotDefaultsRequest(plain with { SandboxNetwork = "open" }));
        var desktop = await client.Put(route, new SetBotDefaultsRequest(plain with { SandboxDesktop = true }));
        var tooManyTokens = await client.Put(route, new SetBotDefaultsRequest(plain with { MaxTokens = Above(tokens) }));
        var tooManySteps = await client.Put(route, new SetBotDefaultsRequest(plain with { MaxSteps = Above(steps) }));

        offered.OpenNetworkAllowed.Should().Be(Setting(nameof(DeploymentPolicy.AllowOpenSandboxNetwork)) == "true");
        offered.DesktopAllowed.Should().Be(Setting(nameof(DeploymentPolicy.AllowDesktopSandboxes)) == "true");
        open.StatusCode.Should().Be(offered.OpenNetworkAllowed ? HttpStatusCode.OK : HttpStatusCode.BadRequest);
        desktop.StatusCode.Should().Be(offered.DesktopAllowed ? HttpStatusCode.OK : HttpStatusCode.BadRequest);
        tooManyTokens.StatusCode.Should().Be(
            tokens is int.MaxValue ? HttpStatusCode.OK : HttpStatusCode.BadRequest,
            "no default may pass the deployment's token ceiling");
        tooManySteps.StatusCode.Should().Be(steps is int.MaxValue ? HttpStatusCode.OK : HttpStatusCode.BadRequest);

        await using var scope = Services.CreateAsyncScope();
        var policies = scope.ServiceProvider.GetRequiredService<PolicyService>();
        var unlocked = policies.Runs(new SpaceSettings());

        var blankLocked = new SpaceSettings { BotDefaults = new BotDefaults { LimitsChangeable = false } };
        policies.Runs(blankLocked).MaxTokens.Should().Be(tokens, "a blank lock inherits the deployment's token limit");
        policies.Runs(blankLocked with { MaxTokensPerRun = 500 }).MaxTokens.Should().Be(500,
            "a blank lock inherits the space's token limit when it is stricter");

        policies.Runs(new SpaceSettings { BotDefaults = new BotDefaults { MaxSteps = int.MaxValue, MaxTokens = int.MaxValue, LimitsChangeable = false } })
            .Should().Be(unlocked, "a locked default never raises a ceiling");
        policies.Runs(new SpaceSettings { BotDefaults = new BotDefaults { MaxSteps = 3, MaxTokens = 1000, MaxDelegations = 0 } })
            .Should().Be(unlocked, "a default bots may change is where a new bot starts, not a ceiling");
        policies.Runs(new SpaceSettings { BotDefaults = new BotDefaults { MaxSteps = 3, MaxTokens = 1000, MaxDelegations = 0, LimitsChangeable = false } })
            .Should().Be(unlocked with { MaxSteps = 3, MaxTokens = 1000, MaxDelegations = 0 });
    }

    [Fact]
    public async Task AllowBotsBuildingBots_decides_whether_a_new_bot_at_the_top_is_given_the_crew_tools()
    {
        var (email, password, _, spaceId) = await SeedPerson("crewlead");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var connection = await client.Post(
            $"/api/spaces/{spaceId}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        connection.StatusCode.Should().Be(HttpStatusCode.Created, await connection.Content.ReadAsStringAsync(Token));
        var connectionId = (await connection.Content.ReadFromJsonAsync<ModelConnectionSummary>(Token))!.Id;
        var created = await client.Post($"/api/spaces/{spaceId}/bots", new CreateBotRequest("Lead", "Lead the crew.", connectionId, null));
        created.StatusCode.Should().Be(HttpStatusCode.Created, await created.Content.ReadAsStringAsync(Token));
        var botId = (await created.Content.ReadFromJsonAsync<BotSummary>(Token))!.Id;

        var tools = (await (await client.Get($"/api/spaces/{spaceId}/bots/{botId}/tools")).Content.ReadFromJsonAsync<List<BotToolEntry>>(Token))!;

        var crew = tools.Where(tool => tool.Name.StartsWith("crew.", StringComparison.Ordinal)).Select(tool => tool.Grant).ToList();
        crew.Should().HaveCount(4, "the crew tools are in every server's catalog");
        crew.Should().OnlyContain(grant => grant == (Setting(nameof(DeploymentPolicy.AllowBotsBuildingBots)) == "true" ? "ask" : "off"));
    }

    [Fact]
    public async Task AllowLocalConnectors_decides_whether_a_person_may_create_a_connector_pairing_code()
    {
        var (email, password, _, spaceId) = await SeedPerson("connectorhost");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        using var response = await client.Post($"/api/spaces/{spaceId}/connectors/pairing");

        response.StatusCode.Should().Be(
            Setting(nameof(DeploymentPolicy.AllowLocalConnectors)) == "true"
                ? HttpStatusCode.Created
                : HttpStatusCode.BadRequest);
    }

    [Fact]
    public void AllowLocalScreen_decides_whether_the_screen_tools_of_a_persons_own_computer_are_offered()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.AllowLocalScreen.Should().Be(Setting(nameof(DeploymentPolicy.AllowLocalScreen)) == "true");
        Services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(LocalScreenTools.Names, "the screen tools are in every server's catalog");
        DeploymentPolicy.Rules.Single(rule => rule.Name == nameof(DeploymentPolicy.AllowLocalScreen)).Enforcement.IsEnforced.Should().BeTrue();
    }

    [Fact]
    public void AllowScreenPilot_decides_whether_a_decision_model_may_work_through_a_plan_on_a_persons_screen()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;
        var allowed = Setting(nameof(DeploymentPolicy.AllowScreenPilot)) == "true";
        var connected = new DecisionConnection { Kind = "typesafe", Address = "https://decisions.example.test", Model = "sample-model", Status = ConnectionStatus.Ready };

        rules.AllowScreenPilot.Should().Be(allowed);
        LocalPilot.Ready(rules, connected).Should().Be(allowed && rules.OffersDecisionModel(connected.Kind), "a run is offered the tool only where the rule is on");
        LocalPilot.Ready(rules, null).Should().BeFalse("a space with no decision model has no fast lane on any server");
        Services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(LocalScreenTools.PilotName, "the tool is in every server's catalog");
        DeploymentPolicy.Rules.Single(rule => rule.Name == nameof(DeploymentPolicy.AllowScreenPilot)).Enforcement.IsEnforced.Should().BeTrue();
    }

    [Fact]
    public void MaxPilotActions_and_MaxPilotSeconds_cap_every_plan()
    {
        var rules = Services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;

        rules.MaxPilotActions.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxPilotActions)));
        rules.MaxPilotSeconds.ToString(CultureInfo.InvariantCulture).Should().Be(Setting(nameof(DeploymentPolicy.MaxPilotSeconds)));
        DeploymentPolicy.Rules.Where(rule => rule.Name is nameof(DeploymentPolicy.MaxPilotActions) or nameof(DeploymentPolicy.MaxPilotSeconds))
            .Should().HaveCount(2).And.OnlyContain(rule => rule.Enforcement.IsEnforced);
    }

    [Fact]
    public async Task SubscriptionSignIn_decides_whether_a_personal_plan_may_be_signed_in_to_and_a_sign_in_open_to_any_app_stays_on()
    {
        var (email, password, _, spaceId) = await SeedPerson("planner");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var path = $"/api/spaces/{spaceId}/model-connections/sign-in";

        var personal = await client.Post(path, new StartModelSignInRequest(plan.Kind, FakeModelSignIn.RedirectUri.AbsoluteUri));
        var anyApp = await client.Post(path, new StartModelSignInRequest(open.Kind, FakeModelSignIn.RedirectUri.AbsoluteUri));

        anyApp.StatusCode.Should().Be(HttpStatusCode.OK);

        if (Setting(nameof(DeploymentPolicy.SubscriptionSignIn)) == nameof(SubscriptionSignInMode.Available))
        {
            personal.StatusCode.Should().Be(HttpStatusCode.OK);
            plan.Begins.Should().Be(1);
        }
        else
        {
            personal.StatusCode.Should().Be(HttpStatusCode.Forbidden);
            (await personal.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Be(ModelCredentials.NotAvailable);
            plan.Begins.Should().Be(0, "nothing is sent for a refused kind");
        }
    }

    [Fact]
    public async Task SubscriptionSignIn_leaves_the_registered_OpenRouter_sign_in_on_under_every_preset_because_its_flow_is_open_to_any_app()
    {
        var (email, password, _, spaceId) = await SeedPerson("router");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var started = await client.Post(
            $"/api/spaces/{spaceId}/model-connections/sign-in",
            new StartModelSignInRequest(OpenRouterSignIn.ConnectionKind, FakeModelSignIn.RedirectUri.AbsoluteUri));

        started.StatusCode.Should().Be(HttpStatusCode.OK, await started.Content.ReadAsStringAsync(Token));
        new Uri((await started.Content.ReadFromJsonAsync<ModelSignInStarted>(Token))!.Address).Host.Should().Be("openrouter.ai");
    }

    [Fact]
    public async Task SubscriptionSignIn_decides_whether_the_claude_plan_may_be_signed_in_to_and_a_server_with_no_runner_says_what_is_missing()
    {
        var (email, password, _, spaceId) = await SeedPerson("claude-planner");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var started = await client.Post($"/api/spaces/{spaceId}/model-connections/sign-in", new StartModelSignInRequest(ClaudeCodeSignIn.ConnectionKind, null));

        if (Setting(nameof(DeploymentPolicy.SubscriptionSignIn)) == nameof(SubscriptionSignInMode.Available))
        {
            started.StatusCode.Should().Be(HttpStatusCode.BadRequest, "the test server has no Claude runner");
            (await started.Content.ReadAsStringAsync(Token)).Should().Contain(ClaudeRunnerOptions.AddressSetting, "the refusal names the setting that is missing");
        }
        else
        {
            started.StatusCode.Should().Be(HttpStatusCode.Forbidden);
            (await started.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Be(ModelCredentials.NotAvailable);
        }
    }

    [Fact]
    public async Task SubscriptionSignIn_refuses_the_xai_plan_on_a_hosted_server_and_keeps_poe_when_its_client_id_is_set()
    {
        var (email, password, _, spaceId) = await SeedPerson("poe");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var path = $"/api/spaces/{spaceId}/model-connections/sign-in";

        if (Setting(nameof(DeploymentPolicy.SubscriptionSignIn)) != nameof(SubscriptionSignInMode.Available))
        {
            var personal = await client.Post(path, new StartModelSignInRequest(XaiPlanSignIn.ConnectionKind, null));

            personal.StatusCode.Should().Be(HttpStatusCode.Forbidden);
            (await personal.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString().Should().Be(ModelCredentials.NotAvailable);
            xaiCalls.Should().BeEmpty("a refused personal plan sends nothing");
        }

        var poe = await client.Post(path, new StartModelSignInRequest(PoeSignIn.ConnectionKind, FakeModelSignIn.RedirectUri.AbsoluteUri));

        poe.StatusCode.Should().Be(HttpStatusCode.OK, await poe.Content.ReadAsStringAsync(Token));
        new Uri((await poe.Content.ReadFromJsonAsync<ModelSignInStarted>(Token))!.Address).Host.Should().Be("poe.com");
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

        // A sign-in kind is a provider kind too, registered beside its sign-in.
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.PlanKind));
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.OpenKind));
        services.AddSingleton<IModelSignIn>(plan);
        services.AddSingleton<IModelSignIn>(open);
        services.AddHttpClient(XaiPlanSignIn.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => new RecordingXai(xaiCalls));
    }

    #endregion

    #region Private Methods

    // One more than a ceiling, or the ceiling itself where it is no limit at all and nothing is above it.
    private static int Above(int most) => most is int.MaxValue ? most : most + 1;

    private string Setting(string rule) => PolicyMatrix.Setting(rule, preset);

    /// <summary>
    /// What the status listing shows for a rule. A hosted server lists no provider kind, so the test server's operator
    /// names the kinds the tests use (<see cref="DroverFactory"/>); every other rule shows the preset's value.
    /// </summary>
    private string ListedSetting(PolicyMatrixRow row) =>
        row.Rule == nameof(DeploymentPolicy.AllowedModelProviderKinds) && preset == DeploymentPolicy.HostedName
            ? string.Join(", ", DroverFactory.HostedTestKinds)
            : row.For(preset);

    /// <summary>A limit's number, where the listing's "No limit" is the largest number there is.</summary>
    private int Limit(string rule) =>
        Setting(rule) is PolicyRule.NoLimit ? int.MaxValue : int.Parse(Setting(rule), CultureInfo.InvariantCulture);

    /// <summary>A signed-in owner of a new space with one bot, and where that bot's schedules are saved.</summary>
    private async Task<(ApiClient Client, string Schedules)> SignedInClientWithBot()
    {
        var (email, password, _, spaceId) = await SeedPerson("scheduler");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var connection = await client.Post(
            $"/api/spaces/{spaceId}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        connection.StatusCode.Should().Be(HttpStatusCode.Created, await connection.Content.ReadAsStringAsync(Token));
        var connectionId = (await connection.Content.ReadFromJsonAsync<ModelConnectionSummary>(Token))!.Id;
        var created = await client.Post($"/api/spaces/{spaceId}/bots", new CreateBotRequest("Briefer", "Brief me.", connectionId, null));
        created.StatusCode.Should().Be(HttpStatusCode.Created, await created.Content.ReadAsStringAsync(Token));
        var botId = (await created.Content.ReadFromJsonAsync<BotSummary>(Token))!.Id;
        return (client, $"/api/spaces/{spaceId}/bots/{botId}/schedules");
    }

    private async Task<ApiClient> SignedInClient()
    {
        var (email, password, _, _) = await SeedPerson("signedin");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    #endregion
}

/// <summary>Counts calls to the xAI sign-in client. A refused kind must not make one.</summary>
file sealed class RecordingXai(List<Uri> calls) : HttpMessageHandler
{
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        lock (calls)
        {
            calls.Add(request.RequestUri ?? new Uri("https://auth.x.ai/oauth2/device/code"));
        }

        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent("{}", Encoding.UTF8, "application/json"),
        });
    }
}

public sealed class SelfHostedPolicyMatrixTests(PostgresServer postgres)
    : PolicyMatrixTests(postgres, DeploymentPolicy.SelfHostedName);

public sealed class HostedPolicyMatrixTests(PostgresServer postgres)
    : PolicyMatrixTests(postgres, DeploymentPolicy.HostedName);

/// <summary>A self-hosted server whose operator turned written patterns on: the one permission the self-hosted preset may loosen.</summary>
public sealed class SelfHostedWrittenPatternsTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private ScriptedModelProvider? model;

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings =>
        new Dictionary<string, string?>(base.Settings) { ["Drover:Policy:Rules:AllowWrittenRulePatterns"] = "true" };

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_operator_may_turn_written_patterns_on_and_the_options_endpoint_says_so()
    {
        var (email, password, _, spaceId) = await SeedPerson("writtenon");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var options = await (await client.Get($"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/rules/options")).Content.ReadFromJsonAsync<BotRuleOptions>(Token);

        options!.WrittenPatterns.Should().BeTrue();
    }

    [Fact]
    public async Task A_written_pattern_rule_is_saved_and_blocks_what_it_matches()
    {
        var (email, password, _, spaceId) = await SeedPerson("writtensaving");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var bot = await NewBot(client, spaceId);

        var saved = await client.Post($"{bot}/rules", new BotRuleBody(
            "No order numbers",
            true,
            "before_reply",
            "block",
            [new("text_matches") { Pattern = @"ORD-\d+" }]));

        saved.StatusCode.Should().Be(HttpStatusCode.Created, await saved.Content.ReadAsStringAsync(Token));

        var matched = await Try(client, bot, "The order ORD-1234 is late.");
        var missed = await Try(client, bot, "Nothing of interest here.");

        matched.Effect.Should().Be("block", "the saved rule fires on a message its pattern matches");
        missed.Effect.Should().BeNull("no rule applies to a message the pattern does not match");
    }

    [Fact]
    public async Task A_written_pattern_over_the_repetition_cap_is_refused_at_save()
    {
        var (email, password, _, spaceId) = await SeedPerson("writtenhostile");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var bot = await NewBot(client, spaceId);

        var refused = await client.Post($"{bot}/rules", new BotRuleBody(
            "Hostile",
            true,
            "before_reply",
            "block",
            [new("text_matches") { Pattern = @"[\s\S]*4[\s\S]{300}Q|Z0" }]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token)).Should().Contain("256", "the refusal names the repetition cap");
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Private Methods

    private static async Task<string> NewBot(ApiClient client, Guid spaceId)
    {
        var connection = await client.Post(
            $"/api/spaces/{spaceId}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        connection.EnsureSuccessStatusCode();
        var connectionId = (await connection.Content.ReadFromJsonAsync<ModelConnectionSummary>(Token))!.Id;
        var created = await client.Post(
            $"/api/spaces/{spaceId}/bots",
            new CreateBotRequest("Helper", "Answer briefly.", connectionId, null));
        created.EnsureSuccessStatusCode();
        var botId = (await created.Content.ReadFromJsonAsync<BotSummary>(Token))!.Id;
        return $"/api/spaces/{spaceId}/bots/{botId}";
    }

    private static async Task<TryRulesResponse> Try(ApiClient client, string bot, string text)
    {
        var response = await client.Post($"{bot}/rules/try", new TryRulesRequest("before_reply", null, null, text));
        response.EnsureSuccessStatusCode();
        return (await response.Content.ReadFromJsonAsync<TryRulesResponse>(Token))!;
    }

    #endregion
}
