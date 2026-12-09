namespace Drover.Server.Tests;

/// <summary>
/// How the operator's sandbox provider key is read: from a setting or a file, held in memory only, never in an answer
/// or the log. A key that is plainly wrong stops the server and names the setting; no key means no sandboxes. How the
/// provider is chosen: the one whose settings are present, or the one the provider setting names, and a choice that
/// cannot work stops the server. Every key here is random text made for the test.
/// </summary>
public sealed class SandboxKeySettingTests
{
    #region Constants

    internal const string TestKeySetting = "Drover:Sandbox:Test:ApiKey";

    private const string DockerEndpoint = "tcp://docker-proxy:2375";

    #endregion

    #region Public Methods

    [Fact]
    public void No_key_registers_no_provider_and_no_sandbox_tool_and_is_not_an_error()
    {
        using var services = Build([]);

        services.GetServices<ISandboxProvider>().Should().BeEmpty();
        services.GetServices<BuiltinTool>().Should().NotContain(tool => SandboxTools.IsSandboxTool(tool.Name) || ComputerTools.IsComputerTool(tool.Name));
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeFalse();
    }

    [Fact]
    public void An_empty_key_setting_means_no_provider()
    {
        using var services = Build(new() { [SandboxServiceExtensions.KeySetting] = string.Empty });

        services.GetServices<ISandboxProvider>().Should().BeEmpty();
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeFalse();
    }

    [Fact]
    public void A_key_in_the_setting_registers_the_provider_and_the_sandbox_tools_with_the_key_held_in_memory()
    {
        var key = NewKey();

        using var services = Build(new()
        {
            [SandboxServiceExtensions.KeySetting] = key,
            ["Drover:Sandbox:E2B:Domain"] = "e2b.example.test",
            ["Drover:Sandbox:E2B:DesktopTemplate"] = "my-desktop",
        });

        services.GetRequiredService<ISandboxProvider>().Kind.Should().Be("e2b");
        services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(SandboxTools.Names).And.Contain(ComputerTools.Names);
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeTrue();
        var options = services.GetRequiredService<IOptions<E2BOptions>>().Value;
        options.ApiKey.Should().Be(key);
        options.Domain.Should().Be("e2b.example.test");
        options.Template.Should().Be("base");
        options.DesktopTemplate.Should().Be("my-desktop");
    }

    [Fact]
    public void A_key_in_a_file_is_read_from_the_file()
    {
        var key = NewKey();
        var path = Path.Combine(Path.GetTempPath(), $"drover-e2b-{Guid.NewGuid():N}");
        File.WriteAllText(path, $"{key}\n");

        try
        {
            using var services = Build(new() { [SandboxServiceExtensions.KeyFileSetting] = path });

            services.GetRequiredService<IOptions<E2BOptions>>().Value.ApiKey.Should().Be(key);
        }
        finally
        {
            File.Delete(path);
        }
    }

    [Theory]
    [InlineData(SandboxServiceExtensions.KeySetting)]
    [InlineData(SandboxServiceExtensions.KeyFileSetting)]
    public void A_key_that_is_not_an_e2b_key_stops_the_server_naming_the_setting_and_never_the_value(string setting)
    {
        var wrong = $"sk_{Convert.ToHexString(RandomNumberGenerator.GetBytes(16))}";
        var path = Path.Combine(Path.GetTempPath(), $"drover-e2b-{Guid.NewGuid():N}");
        File.WriteAllText(path, wrong);

        try
        {
            var build = () => Build(new() { [setting] = setting == SandboxServiceExtensions.KeySetting ? wrong : path });

            build.Should().ThrowExactly<InvalidOperationException>()
                .Which.Message.Should().Contain(setting).And.Contain("e2b_").And.NotContain(wrong);
        }
        finally
        {
            File.Delete(path);
        }
    }

    [Fact]
    public void A_key_given_both_ways_stops_the_server()
    {
        var build = () => Build(new() { [SandboxServiceExtensions.KeySetting] = NewKey(), [SandboxServiceExtensions.KeyFileSetting] = "/run/secrets/e2b" });

        build.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Contain("one way only");
    }

    [Fact]
    public void A_key_file_that_is_not_there_stops_the_server()
    {
        var build = () => Build(new() { [SandboxServiceExtensions.KeyFileSetting] = $"/nonexistent/{Guid.NewGuid():N}" });

        build.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Contain(SandboxServiceExtensions.KeyFileSetting);
    }

    [Theory]
    [InlineData(DeploymentPolicy.SelfHostedName)]
    [InlineData(DeploymentPolicy.HostedName)]
    public void A_provider_with_a_hard_isolation_boundary_is_registered_under_either_preset(string preset)
    {
        DeploymentPolicy.TryGetPreset(preset, out var policy);

        using var services = Build(new() { [SandboxServiceExtensions.KeySetting] = NewKey() }, policy);

        services.GetServices<ISandboxProvider>().Should().ContainSingle();
    }

    [Fact]
    public void A_provider_without_a_hard_boundary_is_left_out_under_the_strict_adapter_rule()
    {
        var provider = new MemorySandboxProvider { Capabilities = MemorySandboxProvider.Everything with { HardBoundary = false } };

        IServiceCollection Register(DeploymentPolicy policy) =>
            new ServiceCollection().AddSandboxProvider(
                policy,
                provider.Capabilities.HardBoundary,
                services => services.AddSingleton<ISandboxProvider>(provider));

        var strict = Register(DeploymentPolicy.SelfHosted with { SandboxAdapters = SandboxAdapterSet.HardBoundaryOnly });
        var open = Register(DeploymentPolicy.SelfHosted);

        strict.Should().NotContain(service => service.ServiceType == typeof(ISandboxProvider), "a shared boundary is not allowed here");
        strict.Should().NotContain(service => service.ServiceType == typeof(IHostedService), "with no provider there is nothing to sweep");
        open.Should().ContainSingle(service => service.ServiceType == typeof(ISandboxProvider));
        E2BSandboxProvider.HardBoundary.Should().BeTrue("E2B is registered under either rule");
    }

    [Fact]
    public void The_sandbox_sweep_runs_only_on_a_server_with_a_provider()
    {
        RegistersSweeper([]).Should().BeFalse("with no provider there is nothing to clear up");
        RegistersSweeper(new() { [SandboxServiceExtensions.KeySetting] = NewKey() }).Should().BeTrue();
    }

    [Fact]
    public void The_provider_setting_selects_the_adapter()
    {
        using var services = Build(
            new() { [SandboxServiceExtensions.ProviderSetting] = "e2b", [TestKeySetting] = NewKey(), [SandboxServiceExtensions.KeySetting] = NewKey() },
            known: [.. SandboxServiceExtensions.Adapters, TestAdapter(hardBoundary: true)]);

        services.GetServices<ISandboxProvider>().Should().ContainSingle().Which.Kind.Should().Be("e2b");
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeTrue();
    }

    [Fact]
    public void An_unset_provider_with_an_e2b_key_uses_e2b()
    {
        using var services = Build(new() { [SandboxServiceExtensions.KeySetting] = NewKey() });

        services.GetServices<ISandboxProvider>().Should().ContainSingle().Which.Kind.Should().Be("e2b");
        services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(SandboxTools.Names);
    }

    [Fact]
    public void An_unset_provider_with_two_keys_stops_the_server_and_names_the_setting()
    {
        var key = NewKey();
        var other = NewKey();

        var build = () => Build(
            new() { [SandboxServiceExtensions.KeySetting] = key, [TestKeySetting] = other },
            known: [.. SandboxServiceExtensions.Adapters, TestAdapter(hardBoundary: true)]);

        build.Should().ThrowExactly<InvalidOperationException>()
            .Which.Message.Should().Be($"Two sandbox provider keys are set. Set {SandboxServiceExtensions.ProviderSetting} to the one to use.");
    }

    [Theory]
    [InlineData("e2b", "Drover:Sandbox:E2B:ApiKey (or ApiKeyFile)")]
    [InlineData("test", TestKeySetting)]
    public void A_named_provider_without_its_key_stops_the_server_and_names_the_setting(string kind, string required)
    {
        var otherKey = NewKey();
        var settings = new Dictionary<string, string?> { [SandboxServiceExtensions.ProviderSetting] = kind };
        settings[kind == "e2b" ? TestKeySetting : SandboxServiceExtensions.KeySetting] = otherKey;

        var build = () => Build(settings, known: [.. SandboxServiceExtensions.Adapters, TestAdapter(hardBoundary: true)]);

        build.Should().ThrowExactly<InvalidOperationException>()
            .Which.Message.Should().Be($"{SandboxServiceExtensions.ProviderSetting} is {kind}, but {required} is not set.")
            .And.NotContain(otherKey);
    }

    [Fact]
    public void An_unknown_provider_stops_the_server()
    {
        var key = NewKey();

        var named = () => Build(new() { [SandboxServiceExtensions.ProviderSetting] = "elsewhere", [SandboxServiceExtensions.KeySetting] = key });
        var pasted = () => Build(new() { [SandboxServiceExtensions.ProviderSetting] = key, [SandboxServiceExtensions.KeySetting] = key });
        var tooLong = () => Build(new() { [SandboxServiceExtensions.ProviderSetting] = new string('x', 33) });

        named.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should()
            .Contain(SandboxServiceExtensions.ProviderSetting).And.Contain("\"elsewhere\"").And.Contain("e2b, docker, none").And.NotContain(key);
        pasted.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should()
            .Contain(SandboxServiceExtensions.ProviderSetting).And.NotContain(key).And.NotContain(key[..8], "a key pasted into the setting is not repeated");
        tooLong.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should()
            .Contain(SandboxServiceExtensions.ProviderSetting).And.NotContain(new string('x', 33));
    }

    [Theory]
    [InlineData("none")]
    [InlineData("None")]
    public void Provider_none_registers_nothing(string value)
    {
        using var services = Build(new() { [SandboxServiceExtensions.ProviderSetting] = value, [SandboxServiceExtensions.KeySetting] = NewKey() });

        services.GetServices<ISandboxProvider>().Should().BeEmpty();
        services.GetServices<BuiltinTool>().Should().NotContain(tool => SandboxTools.IsSandboxTool(tool.Name));
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeFalse();
        RegistersSweeper(new() { [SandboxServiceExtensions.ProviderSetting] = value, [SandboxServiceExtensions.KeySetting] = NewKey() })
            .Should().BeFalse();
    }

    [Fact]
    public async Task Two_providers_stop_the_server()
    {
        var builder = Host.CreateEmptyApplicationBuilder(new HostApplicationBuilderSettings());
        builder.Services.AddDroverSandboxes(new ConfigurationBuilder().Build(), DeploymentPolicy.SelfHosted);
        builder.Services.AddSingleton<ISandboxProvider>(new MemorySandboxProvider());
        builder.Services.AddSingleton<ISandboxProvider>(new MemorySandboxProvider());
        using var host = builder.Build();
        var start = () => host.StartAsync(TestContext.Current.CancellationToken);

        var failure = await start.Should().ThrowExactlyAsync<InvalidOperationException>();

        failure.Which.Message.Should().Be(
            $"More than one sandbox provider is registered. A server uses exactly one. Check {SandboxServiceExtensions.ProviderSetting}.");
    }

    #region Docker

    [Fact]
    public void A_docker_endpoint_alone_registers_the_docker_provider_with_its_settings()
    {
        using var services = Build(new()
        {
            [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint,
            ["Drover:Sandbox:Docker:Image"] = "my-sandbox:1",
            ["Drover:Sandbox:Docker:Runtime"] = "runsc",
            ["Drover:Sandbox:Docker:MemoryMb"] = "512",
            ["Drover:Sandbox:Docker:Cpus"] = "1.5",
            ["Drover:Sandbox:Docker:PidsLimit"] = "300",
        });

        var provider = services.GetRequiredService<ISandboxProvider>();
        var options = services.GetRequiredService<IOptions<DockerOptions>>().Value;

        provider.Kind.Should().Be("docker");
        provider.Capabilities.HardBoundary.Should().BeFalse("containers share the host's kernel");
        provider.Capabilities.Desktop.Should().BeTrue("the default desktop image is offered");
        provider.Capabilities.Networks.Should().BeEquivalentTo(
            [NetworkAccess.Off, NetworkAccess.Allowlist, NetworkAccess.Open],
            "until a settle finds the server is not in a container, every setting is offered and a networked request waits");
        provider.Capabilities.PausesOnItsOwn.Should().BeFalse("the sweep stops idle containers");
        services.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeTrue();
        services.GetServices<BuiltinTool>().Select(tool => tool.Name).Should().Contain(SandboxTools.Names);
        options.Endpoint.Should().Be(DockerEndpoint);
        options.Image.Should().Be("my-sandbox:1");
        options.Runtime.Should().Be("runsc");
        options.MemoryMb.Should().Be(512);
        options.Cpus.Should().Be(1.5);
        options.PidsLimit.Should().Be(300);
    }

    [Fact]
    public async Task The_docker_engine_is_reached_on_a_private_address_even_where_the_deployment_forbids_private_addresses()
    {
        using var engine = new TestWebServer(_ => TestWebServer.Ok("OK"));
        using var services = Build(
            new() { [SandboxServiceExtensions.DockerEndpointSetting] = $"tcp://127.0.0.1:{engine.Port}" },
            DeploymentPolicy.SelfHosted with { AllowPrivateAddresses = false });
        using var client = services.GetRequiredService<IHttpClientFactory>().CreateClient(DockerSandboxProvider.ClientName);

        using var response = await client.GetAsync(new Uri("/_ping", UriKind.Relative), TestContext.Current.CancellationToken);

        (await response.Content.ReadAsStringAsync(TestContext.Current.CancellationToken)).Should().Be("OK");
        engine.Requests.Should().Be(1);
    }

    [Fact]
    public void The_docker_defaults_apply_when_only_the_endpoint_is_set()
    {
        using var services = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint });

        var options = services.GetRequiredService<IOptions<DockerOptions>>().Value;

        options.Image.Should().Be("drover-sandbox:local");
        options.Runtime.Should().BeEmpty();
        options.MemoryMb.Should().Be(2048);
    }

    [Fact]
    public void Docker_offers_a_desktop_by_default_and_none_with_an_empty_image()
    {
        using var standard = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint });
        using var without = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint, ["Drover:Sandbox:Docker:DesktopImage"] = string.Empty });

        var options = standard.GetRequiredService<IOptions<DockerOptions>>().Value;

        options.DesktopImage.Should().Be("drover-sandbox-desktop:local");
        options.DesktopMemoryMb.Should().Be(4096);
        options.DesktopSharedMemoryMb.Should().Be(512);
        standard.GetRequiredService<ISandboxProvider>().Capabilities.Desktop.Should().BeTrue();
        standard.GetRequiredService<ISandboxProvider>().Capabilities.Should().Match<SandboxCapabilities>(caps => caps.CpuAtCreate && caps.MemoryAtCreate);
        without.GetRequiredService<ISandboxProvider>().Capabilities.Desktop.Should().BeFalse("an empty desktop image means no desktops");
    }

    [Fact]
    public void An_e2b_key_wins_over_the_docker_endpoint_that_a_default_install_sets()
    {
        using var services = Build(new() { [SandboxServiceExtensions.KeySetting] = NewKey(), [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint });

        services.GetRequiredService<ISandboxProvider>().Kind.Should().Be("e2b");
    }

    [Fact]
    public void Naming_docker_uses_it_even_with_an_e2b_key_present()
    {
        using var services = Build(new()
        {
            [SandboxServiceExtensions.ProviderSetting] = "docker",
            [SandboxServiceExtensions.KeySetting] = NewKey(),
            [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint,
        });

        services.GetServices<ISandboxProvider>().Should().ContainSingle().Which.Kind.Should().Be("docker");
    }

    [Fact]
    public void Naming_docker_without_an_endpoint_stops_the_server_naming_the_setting()
    {
        var build = () => Build(new() { [SandboxServiceExtensions.ProviderSetting] = "docker" });

        build.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Be(
            $"{SandboxServiceExtensions.ProviderSetting} is docker, but {SandboxServiceExtensions.DockerEndpointSetting} is not set.");
    }

    [Theory]
    [InlineData("elsewhere:2375")]
    [InlineData("ftp://elsewhere:21")]
    public void An_endpoint_that_cannot_be_read_stops_the_server_without_repeating_it(string endpoint)
    {
        var build = () => Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = endpoint });

        build.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Contain("tcp://docker-gate:2375").And.NotContain(endpoint);
    }

    [Fact]
    public void A_limit_that_is_not_a_number_stops_the_server_naming_the_setting()
    {
        var build = () => Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint, ["Drover:Sandbox:Docker:MemoryMb"] = "lots" });

        build.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Contain("Drover:Sandbox:Docker:MemoryMb");
    }

    [Fact]
    public void The_strict_adapter_rule_leaves_a_detected_docker_out_and_stops_the_server_when_it_is_named()
    {
        var strict = DeploymentPolicy.SelfHosted with { SandboxAdapters = SandboxAdapterSet.HardBoundaryOnly };
        using var detected = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint }, strict);
        var named = () => Build(
            new() { [SandboxServiceExtensions.ProviderSetting] = "docker", [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint },
            strict);

        detected.GetServices<ISandboxProvider>().Should().BeEmpty("the hosted rule allows hard boundaries only");
        detected.GetRequiredService<SandboxAvailability>().IsConfigured.Should().BeFalse();
        named.Should().ThrowExactly<InvalidOperationException>().Which.Message.Should().Contain("docker").And.Contain(nameof(DeploymentPolicy.SandboxAdapters));
        DockerSandboxProvider.HardBoundary.Should().BeFalse();
    }

    [Fact]
    public void The_hosted_preset_does_not_register_docker()
    {
        DeploymentPolicy.TryGetPreset(DeploymentPolicy.HostedName, out var hosted);

        using var services = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = DockerEndpoint }, hosted);

        services.GetServices<ISandboxProvider>().Should().BeEmpty();
    }

    [Fact]
    public async Task A_docker_provider_that_cannot_be_reached_is_a_sentence_and_not_a_server_that_will_not_start()
    {
        using var services = Build(new() { [SandboxServiceExtensions.DockerEndpointSetting] = "tcp://127.0.0.1:1" });

        var problem = await services.GetRequiredService<SandboxAvailability>().Problem(TestContext.Current.CancellationToken);

        problem.Should().StartWith("Docker could not be reached").And.Contain("docker-gate");
    }

    [Fact]
    public async Task No_provider_has_no_problem_to_report()
    {
        using var services = Build([]);

        (await services.GetRequiredService<SandboxAvailability>().Problem(TestContext.Current.CancellationToken)).Should().BeNull();
    }

    #endregion

    public static string NewKey() => $"e2b_{Convert.ToHexString(RandomNumberGenerator.GetBytes(20)).ToLowerInvariant()}";

    /// <summary>
    /// A second adapter, for what only a server built with two can show. Its settings are present when
    /// <see cref="TestKeySetting"/> is set; it registers a provider in memory.
    /// </summary>
    internal static SandboxServiceExtensions.SandboxAdapter TestAdapter(bool hardBoundary) =>
        new(
            "test",
            hardBoundary,
            TestKeySetting,
            configuration => !string.IsNullOrWhiteSpace(configuration[TestKeySetting]),
            (services, _) => services.AddSingleton<ISandboxProvider>(new MemorySandboxProvider()));

    #endregion

    #region Private Methods

    private static bool RegistersSweeper(Dictionary<string, string?> settings)
    {
        var services = new ServiceCollection();
        services.AddDroverSandboxes(new ConfigurationBuilder().AddInMemoryCollection(settings).Build(), DeploymentPolicy.SelfHosted);
        return services.Any(service => service.ServiceType == typeof(IHostedService) && service.ImplementationType == typeof(SandboxSweeper));
    }

    private static ServiceProvider Build(
        Dictionary<string, string?> settings,
        DeploymentPolicy? policy = null,
        IReadOnlyList<SandboxServiceExtensions.SandboxAdapter>? known = null)
    {
        var configuration = new ConfigurationBuilder().AddInMemoryCollection(settings).Build();
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddSingleton(TimeProvider.System);
        services.AddSingleton<SandboxAvailability>();
        // The server's own registration provides Data Protection; the egress tokens a networked sandbox is given need it.
        services.AddSingleton<Microsoft.AspNetCore.DataProtection.IDataProtectionProvider>(
            new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider());
        // The server always has a file store; sharing a sandbox file needs it. Nothing here writes to it.
        services.AddSingleton<IFileStore>(new LocalFileStore(Path.Combine(Path.GetTempPath(), $"drover-files-{Guid.NewGuid():N}")));
        // The server's data registration provides the command locks; nothing here opens a connection through them.
        services.AddSingleton(provider => new SandboxCommandLocks(
            "Host=unused", provider.GetRequiredService<ILogger<SandboxCommandLocks>>()));
        // The engine's registration provides the run scopes the broker opens its transactions through; nothing here
        // opens one.
        services.AddSingleton<RunScopes>();
        // The engine's registration provides the git credentials a command is given; with no git host registered here,
        // no command is given any.
        services.AddSingleton<GitHostAccess>();
        // The engine's registration provides the catalog of model providers the screen reader picks one from.
        services.AddSingleton<ModelProviderCatalog>();
        // The engine's registration provides what a model call sends, which the screen reader needs; nothing here
        // makes a model call or takes a lock.
        services.AddSingleton(provider => new ModelCredentialLocks(
            "Host=unused", provider.GetRequiredService<ILogger<ModelCredentialLocks>>()));
        services.AddSingleton<ModelCredentials>();
        services.AddDroverSandboxes(configuration, policy ?? DeploymentPolicy.SelfHosted, known ?? SandboxServiceExtensions.Adapters);
        return services.BuildServiceProvider();
    }

    #endregion
}


/// <summary>
/// The server started with a sandbox provider key, under each preset: the provider is there, the status page says
/// only "configured", and the key appears in no answer and no log line.
/// </summary>
public abstract class SandboxServerTests(PostgresServer postgres, string preset) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly string key = SandboxKeySettingTests.NewKey();

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings
    {
        get
        {
            var settings = new Dictionary<string, string?>(base.Settings)
            {
                ["DROVER_POLICY"] = preset,
                [SandboxServiceExtensions.KeySetting] = key,
            };

            foreach (var (name, value) in preset == DeploymentPolicy.HostedName ? KeyRingCertificate.Settings : [])
            {
                settings[name] = value;
            }

            return settings;
        }
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_server_has_the_provider_and_says_only_that_one_is_configured_and_the_key_is_in_no_answer_or_log()
    {
        var (email, password, _, spaceId) = await SeedPerson("sandboxowner");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var bodies = new List<string>();

        foreach (var path in new[] { "/api/status", $"/api/spaces/{spaceId}/status", $"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/sandbox/options" })
        {
            var response = await client.Get(path);
            response.StatusCode.Should().Be(HttpStatusCode.OK, path);
            bodies.Add(await response.Content.ReadAsStringAsync(Token));
        }

        Services.GetServices<ISandboxProvider>().Should().ContainSingle();
        bodies.Should().OnlyContain(body => !body.Contains(key, StringComparison.Ordinal));
        bodies.Should().OnlyContain(body => !body.Contains("e2b", StringComparison.OrdinalIgnoreCase), "no answer names the provider");
        Logs.AllText().Should().NotContain(key);

        var options = JsonSerializer.Deserialize<BotSandboxOptions>(bodies[2], JsonSerializerOptions.Web)!;
        options.Available.Should().BeTrue();

        if (preset == DeploymentPolicy.SelfHostedName)
        {
            var status = JsonSerializer.Deserialize<StatusReport>(bodies[1], JsonSerializerOptions.Web)!;
            status.Rows.Should().ContainSingle(row => row.Name == "Sandboxes").Which.Should().Match<StatusRow>(row =>
                row.Area == "server" && row.State == "ok" && row.Summary.StartsWith("Configured.", StringComparison.Ordinal));
        }
    }

    [Fact]
    public async Task The_sizes_offered_follow_the_provider_and_the_deployments_ceiling()
    {
        var (email, password, _, spaceId) = await SeedPerson("sandboxsizes");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var options = (await (await client.Get($"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/sandbox/options")).Content.ReadFromJsonAsync<BotSandboxOptions>(Token))!;

        options.CustomSize.Should().BeTrue("the provider sets cores at creation");
        options.Sizes!.Select(size => size.Label).Should().OnlyContain(label => !label.Contains("GB", StringComparison.Ordinal), "the provider cannot set memory, so no label promises it");

        if (preset == DeploymentPolicy.HostedName)
        {
            options.Sizes!.Select(size => size.Name).Should().Equal("small", "standard");
            options.MaxCpu.Should().Be(DeploymentPolicy.HostedMaxSandboxCpu);
        }
        else
        {
            options.Sizes!.Select(size => size.Name).Should().Equal("small", "standard", "large");
            options.MaxCpu.Should().BeNull();
        }
    }

    [Fact]
    public async Task The_sandbox_sweep_runs_when_the_server_starts()
    {
        Services.GetServices<IHostedService>().OfType<SandboxSweeper>().Should().ContainSingle();
        var watch = Stopwatch.StartNew();

        while (await SweepsLogged(AdminConnectionString) == 0)
        {
            (watch.Elapsed < TimeSpan.FromSeconds(30)).Should().BeTrue("the first pass runs as the server starts");
            await Task.Delay(100, Token);
        }
    }

    /// <summary>How many times the sweep's function was called, from its own audit rows.</summary>
    public static async Task<long> SweepsLogged(string adminConnectionString)
    {
        await using var connection = new NpgsqlConnection(adminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("SELECT count(*) FROM sys.audit WHERE function_name = 'sandboxes_to_sweep'", connection);
        return (long)(await command.ExecuteScalarAsync(Token))!;
    }

    #endregion
}

public sealed class SelfHostedSandboxServerTests(PostgresServer postgres) : SandboxServerTests(postgres, DeploymentPolicy.SelfHostedName);

public sealed class HostedSandboxServerTests(PostgresServer postgres) : SandboxServerTests(postgres, DeploymentPolicy.HostedName);


/// <summary>A server without a sandbox provider key: no sandboxes, and the status page and editor say so.</summary>
public sealed class NoSandboxServerTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Public Methods

    [Fact]
    public async Task The_status_page_says_sandboxes_are_not_configured_and_the_editor_is_told_none_is_available()
    {
        var (email, password, _, spaceId) = await SeedPerson("nosandbox");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var status = (await (await client.Get($"/api/spaces/{spaceId}/status")).Content.ReadFromJsonAsync<StatusReport>(Token))!;
        var options = (await (await client.Get($"/api/spaces/{spaceId}/bots/{Guid.CreateVersion7()}/sandbox/options")).Content.ReadFromJsonAsync<BotSandboxOptions>(Token))!;

        Services.GetServices<ISandboxProvider>().Should().BeEmpty();
        Services.GetServices<IHostedService>().OfType<SandboxSweeper>().Should().BeEmpty();
        (await SandboxServerTests.SweepsLogged(AdminConnectionString)).Should().Be(0);
        status.Rows.Should().ContainSingle(row => row.Name == "Sandboxes").Which.State.Should().Be("off");
        options.Available.Should().BeFalse();
    }

    #endregion
}

/// <summary>
/// A server whose Docker engine cannot be reached still starts. The status page says sandboxes are configured but
/// cannot be made right now, in words that say what to check, and the editor still offers them.
/// </summary>
public sealed class UnreachableDockerServerTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings =>
        new Dictionary<string, string?>(base.Settings)
        {
            [SandboxServiceExtensions.DockerEndpointSetting] = "tcp://127.0.0.1:1",
        };

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_status_page_says_a_sandbox_cannot_be_made_and_what_to_check()
    {
        var (email, password, _, spaceId) = await SeedPerson("dockerdown");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();

        var status = (await (await client.Get($"/api/spaces/{spaceId}/status")).Content.ReadFromJsonAsync<StatusReport>(Token))!;

        Services.GetServices<ISandboxProvider>().Should().ContainSingle().Which.Kind.Should().Be("docker");
        var row = status.Rows.Should().ContainSingle(found => found.Name == "Sandboxes").Which;
        row.State.Should().Be("problem");
        row.Summary.Should().StartWith("Configured, but a sandbox cannot be made right now.").And.Contain("docker compose ps");
    }

    #endregion
}
