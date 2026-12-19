namespace Drover.Domain.Tests;

public sealed class DeploymentPolicyTests
{
    #region Private Fields

    private static readonly ServerFacts protectedServer = new(KeyRingProtectedByCertificate: true, HoldsMigrationCredential: false);

    #endregion

    #region Public Methods

    [Fact]
    public void Every_property_of_the_policy_has_exactly_one_rule_and_every_rule_names_a_property()
    {
        var properties = typeof(DeploymentPolicy)
            .GetProperties(BindingFlags.Public | BindingFlags.Instance)
            .Select(property => property.Name);

        DeploymentPolicy.Rules.Select(rule => rule.Name).Should().BeEquivalentTo(properties);
    }

    [Fact]
    public void The_hosted_preset_is_never_looser_than_the_self_hosted_one()
    {
        var looser = DeploymentPolicy.Rules
            .Where(rule => rule.Looseness(DeploymentPolicy.Hosted) > rule.Looseness(DeploymentPolicy.SelfHosted))
            .Select(rule => rule.Name);

        looser.Should().BeEmpty();
    }

    [Fact]
    public void The_hosted_preset_is_at_its_strictest_for_every_locked_rule_the_owner_has_not_decided_to_allow_there()
    {
        var loose = DeploymentPolicy.Rules
            .Where(rule => rule.IsLocked && !rule.IsAllowedWhenHosted)
            .Where(rule => rule.Looseness(DeploymentPolicy.Hosted) > 0)
            .Select(rule => rule.Name);

        loose.Should().BeEmpty();
    }

    [Fact]
    public void The_rules_allowed_when_hosted_are_exactly_the_owners_decisions_and_each_is_on_there_and_can_be_turned_off()
    {
        var allowed = DeploymentPolicy.Rules.Where(rule => rule.IsAllowedWhenHosted).ToList();

        allowed.Select(rule => rule.Name).Should().Equal(
            nameof(DeploymentPolicy.AllowLocalConnectors),
            nameof(DeploymentPolicy.AllowLocalScreen),
            nameof(DeploymentPolicy.AllowBotsBuildingBots),
            nameof(DeploymentPolicy.AllowBotMessaging),
            nameof(DeploymentPolicy.AllowConversationSummaries),
            nameof(DeploymentPolicy.AllowInitiative));
        allowed.Select(rule => $"{rule.IsLocked} {rule.ReadText(DeploymentPolicy.Hosted)}").Should().AllBe("True true", "each is locked and on in the hosted preset");
        (DeploymentPolicy.Hosted with
        {
            AllowLocalConnectors = false,
            AllowLocalScreen = false,
            AllowBotsBuildingBots = false,
            AllowBotMessaging = false,
            AllowConversationSummaries = false,
            AllowInitiative = false,
        })
            .FindLoosenedRules(DeploymentPolicy.Hosted).Should().BeEmpty("an operator may always turn one off");
    }

    [Fact]
    public void A_rule_allowed_when_hosted_does_not_hide_any_other_rule_left_loose()
    {
        var accidentallyLoose = DeploymentPolicy.Hosted with { AllowDesktopSandboxes = true };

        accidentallyLoose.FindLoosenedRules(DeploymentPolicy.Hosted).Should().Equal(nameof(DeploymentPolicy.AllowDesktopSandboxes));
        DeploymentPolicy.Rules.Where(rule => rule.IsLocked && !rule.IsAllowedWhenHosted && rule.Looseness(accidentallyLoose) > 0)
            .Select(rule => rule.Name).Should().Equal(nameof(DeploymentPolicy.AllowDesktopSandboxes));
    }

    [Fact]
    public void A_preset_is_found_by_its_name_and_an_unknown_name_is_reported()
    {
        DeploymentPolicy.TryGetPreset("hosted", out var hosted).Should().BeTrue();
        DeploymentPolicy.TryGetPreset("self_hosted", out var selfHosted).Should().BeTrue();
        DeploymentPolicy.TryGetPreset("Hosted ", out _).Should().BeFalse();
        DeploymentPolicy.TryGetPreset(null, out _).Should().BeFalse();

        hosted.Should().Be(DeploymentPolicy.Hosted);
        selfHosted.Should().Be(DeploymentPolicy.SelfHosted);
    }

    [Fact]
    public void Each_locked_rule_set_to_its_self_hosted_value_is_reported_as_loosened_under_hosted()
    {
        foreach (var rule in DeploymentPolicy.Rules.Where(rule => rule.IsLocked))
        {
            var property = typeof(DeploymentPolicy).GetProperty(rule.Name)!;
            var loosened = DeploymentPolicy.Hosted with { };
            property.SetValue(loosened, property.GetValue(DeploymentPolicy.SelfHosted));

            var found = loosened.FindLoosenedRules(DeploymentPolicy.Hosted);

            if (rule.Looseness(DeploymentPolicy.SelfHosted) > rule.Looseness(DeploymentPolicy.Hosted))
            {
                found.Should().Equal(rule.Name);
            }
            else
            {
                found.Should().BeEmpty();
            }
        }
    }

    [Fact]
    public void A_rule_tightened_beyond_the_preset_is_not_a_problem()
    {
        var tightened = DeploymentPolicy.SelfHosted with { AllowPrivateAddresses = false, SpaceQuotas = QuotaMode.SetByOperator };

        tightened.FindLoosenedRules(DeploymentPolicy.SelfHosted).Should().BeEmpty();
    }

    [Fact]
    public void A_limit_of_zero_or_less_is_not_a_value_the_rule_has()
    {
        var problems = (DeploymentPolicy.SelfHosted with { MaxModelListBytes = 0, MaxModelsPerConnection = -1 }).FindProblems(
            DeploymentPolicy.SelfHostedName,
            DeploymentPolicy.SelfHosted,
            null,
            new ServerFacts(KeyRingProtectedByCertificate: false, HoldsMigrationCredential: false));

        problems.Should().Contain(problem => problem.StartsWith(nameof(DeploymentPolicy.MaxModelListBytes), StringComparison.Ordinal));
        problems.Should().Contain(problem => problem.StartsWith(nameof(DeploymentPolicy.MaxModelsPerConnection), StringComparison.Ordinal));
    }

    [Fact]
    public void A_self_hosted_operator_may_raise_any_limit()
    {
        var raised = DeploymentPolicy.SelfHosted with
        {
            MaxDelegationDepth = 50,
            MaxDelegationTreeCostCents = 1_000_000,
            MaxTokensPerRun = 50_000_000,
            MaxRulesPerBot = 500,
            MaxSandboxRetentionDays = 60,
        };

        raised.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new(false, false))
            .Should().BeEmpty("a limit on a self-hosted server is a safe default its operator may raise");
        raised.FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Contain(
                [nameof(DeploymentPolicy.MaxDelegationDepth), nameof(DeploymentPolicy.MaxRulesPerBot), nameof(DeploymentPolicy.MaxSandboxRetentionDays)],
                "the hosted preset still holds every limit");
    }

    [Fact]
    public void Only_self_hosted_may_raise_the_delivery_cap_and_log_retention()
    {
        var selfHosted = DeploymentPolicy.SelfHosted with
        {
            MaxCallDeliveriesPerRoutinePerDay = int.MaxValue,
            RoutineDeliveryLogDays = 365,
        };
        selfHosted.FindLoosenedRules(DeploymentPolicy.SelfHosted, limitsAreDefaults: true).Should().BeEmpty();
        var hosted = DeploymentPolicy.Hosted with
        {
            MaxCallDeliveriesPerRoutinePerDay = int.MaxValue,
            RoutineDeliveryLogDays = 365,
        };
        hosted.FindLoosenedRules(DeploymentPolicy.Hosted).Should().BeEquivalentTo([
            nameof(DeploymentPolicy.MaxCallDeliveriesPerRoutinePerDay), nameof(DeploymentPolicy.RoutineDeliveryLogDays),
        ]);
    }


    [Fact]
    public void Hosted_preset_disables_phone_calls_and_caps_call_duration()
    {
        DeploymentPolicy.SelfHosted.AllowPhoneCalls.Should().BeTrue();
        DeploymentPolicy.SelfHosted.MaxPhoneCallMinutes.Should().Be(15);
        DeploymentPolicy.Hosted.AllowPhoneCalls.Should().BeFalse();
        DeploymentPolicy.Hosted.MaxPhoneCallMinutes.Should().Be(10);

        (DeploymentPolicy.Hosted with { AllowPhoneCalls = true }).FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Equal(nameof(DeploymentPolicy.AllowPhoneCalls));
        (DeploymentPolicy.Hosted with { MaxPhoneCallMinutes = 11 })
            .FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Equal(nameof(DeploymentPolicy.MaxPhoneCallMinutes));
        (DeploymentPolicy.Hosted with { MaxPhoneCallMinutes = 11 })
            .FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, null, new ServerFacts(true, false))
            .Should()
            .Contain(problem => problem.Contains(nameof(DeploymentPolicy.MaxPhoneCallMinutes), StringComparison.Ordinal));
    }

    [Fact]
    public void A_self_hosted_operator_may_raise_the_phone_call_minute_cap()
    {
        var raised = DeploymentPolicy.SelfHosted with { MaxPhoneCallMinutes = 60 };

        raised.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new ServerFacts(false, false))
            .Should().BeEmpty("a self-hosted operator may raise the phone call cap on their own server");
        raised.FindLoosenedRules(DeploymentPolicy.SelfHosted, limitsAreDefaults: true)
            .Should().BeEmpty("a limit is a default the self-hosted operator may raise, not a ceiling");

        var noLimit = DeploymentPolicy.SelfHosted with { MaxPhoneCallMinutes = int.MaxValue };
        noLimit.FindLoosenedRules(DeploymentPolicy.SelfHosted, limitsAreDefaults: true).Should().BeEmpty();
        DeploymentPolicy.Rules.Single(rule => rule.Name == nameof(DeploymentPolicy.MaxPhoneCallMinutes)).ReadText(noLimit)
            .Should().Be(PolicyRule.NoLimit);
    }

    [Fact]
    public void The_routine_count_of_a_bot_is_twenty_in_both_presets_and_only_a_self_hosted_operator_may_raise_it()
    {
        DeploymentPolicy.SelfHosted.MaxSchedulesPerBot.Should().Be(20);
        DeploymentPolicy.Hosted.MaxSchedulesPerBot.Should().Be(20);
        var raised = DeploymentPolicy.SelfHosted with { MaxSchedulesPerBot = int.MaxValue };

        raised.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new ServerFacts(false, false))
            .Should().BeEmpty("a self-hosted operator may raise the count or set no limit");
        DeploymentPolicy.Rules.Single(rule => rule.Name == nameof(DeploymentPolicy.MaxSchedulesPerBot)).ReadText(raised)
            .Should().Be(PolicyRule.NoLimit);
        (DeploymentPolicy.Hosted with { MaxSchedulesPerBot = 21 }).FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Equal(nameof(DeploymentPolicy.MaxSchedulesPerBot));

        foreach (var notAValue in new[] { 0, -1 })
        {
            (DeploymentPolicy.SelfHosted with { MaxSchedulesPerBot = notAValue })
                .FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new ServerFacts(false, false))
                .Should().Contain($"{nameof(DeploymentPolicy.MaxSchedulesPerBot)} is not one of the values this rule has.", "a count of {0} stops the server at start", notAValue);
        }
    }

    [Fact]
    public void A_hosted_operator_may_not_raise_a_limit_past_the_preset()
    {
        var hosted = DeploymentPolicy.Hosted with { MaxRulesPerBot = 51, MaxSandboxRetentionDays = 15 };

        hosted.FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().BeEquivalentTo([nameof(DeploymentPolicy.MaxRulesPerBot), nameof(DeploymentPolicy.MaxSandboxRetentionDays)]);
        hosted.FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, null, new ServerFacts(true, false))
            .Should().Contain(problem => problem.Contains(nameof(DeploymentPolicy.MaxRulesPerBot), StringComparison.Ordinal))
            .And.Contain(problem => problem.Contains(nameof(DeploymentPolicy.MaxSandboxRetentionDays), StringComparison.Ordinal));
    }

    [Fact]
    public void Locked_permissions_stay_locked_for_a_self_hosted_operator()
    {
        var loosened = DeploymentPolicy.SelfHosted with
        {
            AllowHostStdioMcp = true,
            AllowOperatorContentAccess = true,
            AllowTelemetryContent = true,
            RequireSetupCode = false,
        };

        loosened.FindLoosenedRules(DeploymentPolicy.SelfHosted, limitsAreDefaults: true)
            .Should().BeEquivalentTo(
                [nameof(DeploymentPolicy.AllowHostStdioMcp), nameof(DeploymentPolicy.AllowOperatorContentAccess), nameof(DeploymentPolicy.AllowTelemetryContent), nameof(DeploymentPolicy.RequireSetupCode)]);
    }

    [Fact]
    public void Only_written_patterns_and_expo_push_may_be_loosened_by_a_self_hosted_operator()
    {
        DeploymentPolicy.Rules.Where(rule => rule.SelfHostedMayLoosen)
            .Select(rule => rule.Name)
            .Should().BeEquivalentTo(
                nameof(DeploymentPolicy.AllowWrittenRulePatterns),
                nameof(DeploymentPolicy.AllowExpoPush));
    }

    [Fact]
    public void A_self_hosted_operator_may_turn_on_written_patterns_but_a_hosted_operator_may_not()
    {
        var selfHosted = DeploymentPolicy.SelfHosted with { AllowWrittenRulePatterns = true };
        var hosted = DeploymentPolicy.Hosted with { AllowWrittenRulePatterns = true };

        selfHosted.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new ServerFacts(false, false))
            .Should().BeEmpty("a self-hosted operator may turn written patterns on; the save-time checks refuse what can be refused there, and the decision to accept the rest is the operator's");
        hosted.FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Contain(nameof(DeploymentPolicy.AllowWrittenRulePatterns), "the hosted preset keeps written patterns locked off");
        hosted.FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, null, new ServerFacts(true, false))
            .Should().Contain(problem => problem.Contains(nameof(DeploymentPolicy.AllowWrittenRulePatterns), StringComparison.Ordinal));
    }

    [Fact]
    public void The_unmetered_call_bound_is_a_default_on_self_hosted_and_a_ceiling_on_hosted()
    {
        DeploymentPolicy.SelfHosted.MaxUnmeteredModelCallsPerRun.Should().Be(200);
        DeploymentPolicy.Hosted.MaxUnmeteredModelCallsPerRun.Should().Be(50);

        var raised = DeploymentPolicy.SelfHosted with { MaxUnmeteredModelCallsPerRun = 1000 };
        var unlimited = DeploymentPolicy.SelfHosted with { MaxUnmeteredModelCallsPerRun = int.MaxValue };

        raised.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new(false, false))
            .Should().BeEmpty("the operator may raise the safety bound on their own server");
        unlimited.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new(false, false))
            .Should().BeEmpty("the largest value stands for no limit");
        DeploymentPolicy.Rules.Single(rule => rule.Name == nameof(DeploymentPolicy.MaxUnmeteredModelCallsPerRun)).ReadText(unlimited)
            .Should().Be(PolicyRule.NoLimit);
        raised.FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Contain(nameof(DeploymentPolicy.MaxUnmeteredModelCallsPerRun), "it is looser than the hosted preset");
        (DeploymentPolicy.Hosted with { MaxUnmeteredModelCallsPerRun = 51 })
            .FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, null, new(false, false))
            .Should().Contain(problem => problem.StartsWith(nameof(DeploymentPolicy.MaxUnmeteredModelCallsPerRun), StringComparison.Ordinal));
    }

    [Fact]
    public void A_self_hosted_server_sets_no_limit_on_model_calls_or_on_the_runs_of_a_tree()
    {
        DeploymentPolicy.SelfHosted.MaxStepsPerRun.Should().Be(int.MaxValue);
        DeploymentPolicy.SelfHosted.MaxRunsPerDelegationTree.Should().Be(int.MaxValue);
        new DelegationLimits(5, int.MaxValue, 100).MaxHandoffs.Should().Be(int.MaxValue, "no limit has nothing to subtract from");
        new DelegationLimits(5, 50, 100).MaxHandoffs.Should().Be(49);
        DeploymentPolicy.Hosted.MaxStepsPerRun.Should().Be(50);
        DeploymentPolicy.Hosted.MaxRunsPerDelegationTree.Should().Be(50);
    }

    [Fact]
    public void Operator_can_set_a_model_call_ceiling_in_deployment_policy()
    {
        var capped = DeploymentPolicy.SelfHosted with { MaxStepsPerRun = 100 };

        capped.MaxStepsPerRun.Should().Be(100, "the operator's model-call ceiling is kept");
        capped.FindLoosenedRules(DeploymentPolicy.SelfHosted, limitsAreDefaults: true)
            .Should().BeEmpty("on a self-hosted server a limit is a default the operator may set, not a loosening");
        capped.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new(false, false))
            .Should().BeEmpty("a finite model-call ceiling is a value the rule has and the server may start with");
    }

    [Fact]
    public void Voice_is_unbounded_on_a_self_hosted_server_except_for_the_recording_it_holds_in_memory()
    {
        DeploymentPolicy.SelfHosted.MaxVoiceRecordingBytes.Should().Be(25 * 1024 * 1024);
        DeploymentPolicy.SelfHosted.MaxReadAloudCharacters.Should().Be(int.MaxValue);
        DeploymentPolicy.SelfHosted.MaxCallMinutes.Should().Be(int.MaxValue);
        DeploymentPolicy.Hosted.MaxVoiceRecordingBytes.Should().Be(10 * 1024 * 1024);
        DeploymentPolicy.Hosted.MaxReadAloudCharacters.Should().Be(8000);
        DeploymentPolicy.Hosted.MaxCallMinutes.Should().Be(30);
        (DeploymentPolicy.SelfHosted with { MaxVoiceRecordingBytes = 100 * 1024 * 1024 })
            .FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, null, new(false, false))
            .Should().BeEmpty("the recording limit is a default a self-hosted operator may raise");
        (DeploymentPolicy.Hosted with { MaxCallMinutes = 31 }).FindLoosenedRules(DeploymentPolicy.Hosted)
            .Should().Equal(nameof(DeploymentPolicy.MaxCallMinutes));
    }

    [Fact]
    public void A_limit_at_the_largest_number_reads_as_no_limit()
    {
        foreach (var rule in DeploymentPolicy.Rules.Where(rule => rule.IsLimit))
        {
            var raised = DeploymentPolicy.SelfHosted with { };
            typeof(DeploymentPolicy).GetProperty(rule.Name)!.SetValue(raised, int.MaxValue);

            rule.ReadText(raised).Should().Be(PolicyRule.NoLimit, rule.Name);
        }
    }

    [Fact]
    public void A_limit_at_the_largest_number_reads_as_no_limit_and_any_other_as_its_number()
    {
        string Text(string name, DeploymentPolicy policy) => DeploymentPolicy.Rules.Single(rule => rule.Name == name).ReadText(policy);

        Text(nameof(DeploymentPolicy.MaxCallMinutes), DeploymentPolicy.SelfHosted).Should().Be(PolicyRule.NoLimit);
        Text(nameof(DeploymentPolicy.MaxReadAloudCharacters), DeploymentPolicy.SelfHosted).Should().Be("No limit");
        Text(nameof(DeploymentPolicy.MaxRunsPerDelegationTree), DeploymentPolicy.SelfHosted).Should().Be("No limit");
        Text(nameof(DeploymentPolicy.MaxStepsPerRun), DeploymentPolicy.SelfHosted).Should().Be("No limit");
        Text(nameof(DeploymentPolicy.MaxCallMinutes), DeploymentPolicy.Hosted).Should().Be("30");
        Text(nameof(DeploymentPolicy.MaxVoiceRecordingBytes), DeploymentPolicy.SelfHosted).Should().Be("26214400");
    }

    [Fact]
    public void A_limit_looser_than_the_hosted_preset_is_reported_as_loosened()
    {
        var loosened = DeploymentPolicy.Hosted with { MaxModelListBytes = DeploymentPolicy.SelfHostedMaxModelListBytes };

        loosened.FindLoosenedRules(DeploymentPolicy.Hosted).Should().Equal(nameof(DeploymentPolicy.MaxModelListBytes));
        (DeploymentPolicy.Hosted with { MaxModelListBytes = 1024 }).FindLoosenedRules(DeploymentPolicy.Hosted).Should().BeEmpty();
    }

    [Fact]
    public void Open_registration_is_the_one_rule_an_operator_of_a_hosted_server_may_open()
    {
        var open = DeploymentPolicy.Hosted with { OpenRegistration = true };

        open.FindLoosenedRules(DeploymentPolicy.Hosted).Should().BeEmpty();
        DeploymentPolicy.Rules.Where(rule => !rule.IsLocked).Select(rule => rule.Name)
            .Should().Equal(nameof(DeploymentPolicy.OpenRegistration));
    }

    [Fact]
    public void The_hosted_preset_without_a_certificate_cannot_start_and_names_the_rule()
    {
        var problems = DeploymentPolicy.Hosted.FindProblems(
            DeploymentPolicy.HostedName,
            DeploymentPolicy.Hosted,
            termsVersion: null,
            new ServerFacts(KeyRingProtectedByCertificate: false, HoldsMigrationCredential: false));

        problems.Should().ContainSingle().Which.Should().Contain(nameof(DeploymentPolicy.KeyRingProtection));
    }

    [Fact]
    public void The_hosted_preset_with_a_migration_credential_in_the_server_cannot_start_and_names_the_rule()
    {
        var problems = DeploymentPolicy.Hosted.FindProblems(
            DeploymentPolicy.HostedName,
            DeploymentPolicy.Hosted,
            termsVersion: null,
            new ServerFacts(KeyRingProtectedByCertificate: true, HoldsMigrationCredential: true));

        problems.Should().ContainSingle().Which.Should().Contain(nameof(DeploymentPolicy.AllowMigrationCredentialInServer));
    }

    [Fact]
    public void Open_registration_that_asks_for_terms_needs_a_terms_version()
    {
        var open = DeploymentPolicy.Hosted with { OpenRegistration = true };

        open.FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, termsVersion: " ", protectedServer)
            .Should().ContainSingle().Which.Should().Contain(nameof(DeploymentPolicy.RequireTermsAcceptance));
        open.FindProblems(DeploymentPolicy.HostedName, DeploymentPolicy.Hosted, termsVersion: "2026-11", protectedServer)
            .Should().BeEmpty();
    }

    [Fact]
    public void The_self_hosted_preset_starts_with_nothing_configured()
    {
        DeploymentPolicy.SelfHosted
            .FindProblems(
                DeploymentPolicy.SelfHostedName,
                DeploymentPolicy.SelfHosted,
                termsVersion: null,
                new ServerFacts(KeyRingProtectedByCertificate: false, HoldsMigrationCredential: true))
            .Should().BeEmpty();
    }

    [Fact]
    public void Open_registration_while_private_addresses_are_allowed_cannot_start_and_names_both_settings()
    {
        var open = DeploymentPolicy.SelfHosted with { OpenRegistration = true };
        var closedToPrivate = open with { AllowPrivateAddresses = false };

        open.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, termsVersion: null, protectedServer)
            .Should().ContainSingle().Which.Should()
            .Contain($"Drover:Policy:Rules:{nameof(DeploymentPolicy.AllowPrivateAddresses)}")
            .And.Contain($"Drover:Policy:Rules:{nameof(DeploymentPolicy.OpenRegistration)}");
        closedToPrivate.FindProblems(DeploymentPolicy.SelfHostedName, DeploymentPolicy.SelfHosted, termsVersion: null, protectedServer)
            .Should().BeEmpty();
        DeploymentPolicy.SelfHosted.AllowPrivateAddresses.Should().BeTrue();
    }

    #endregion
}
