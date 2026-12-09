namespace Drover.Adapters.Tests;

/// <summary>
/// The Docker adapter's network topology against an in-memory engine: what it makes for a sandbox that can reach the
/// web, what it never makes, how it changes a live sandbox, and what a failure leaves behind.
/// </summary>
public sealed class DockerNetworkTests
{
    #region Private Fields

    private const string EgressToken = "egress-token-for-tests";

    private static readonly CancellationToken cancel = TestContext.Current.CancellationToken;

    #endregion

    #region Claims

    [Fact]
    public async Task Claims_only_a_closed_network_until_the_server_container_is_found()
    {
        var (provider, _) = Start();

        provider.Capabilities.Networks.Should().BeEquivalentTo([NetworkAccess.Off]);
        provider.Capabilities.CanLockEgress.Should().BeFalse();

        await provider.Settle(cancel);

        provider.Capabilities.Networks.Should().BeEquivalentTo([NetworkAccess.Off, NetworkAccess.Allowlist, NetworkAccess.Open]);
        provider.Capabilities.CanLockEgress.Should().BeTrue("egress is locked to the proxy by the network itself");
        provider.Note.Should().BeNull();
    }

    [Fact]
    public async Task Finds_the_server_by_the_short_id_its_host_name_carries_without_reading_its_settings()
    {
        var (provider, engine) = Start(options => options.ServerContainer = FakeDockerEngine.ServerId[..12]);

        await provider.Settle(cancel);

        provider.Capabilities.CanLockEgress.Should().BeTrue();
        engine.Calls.Should().NotContain(call => call.Contains("/containers/server", StringComparison.Ordinal), "the engine proxy describes no container but a sandbox");
    }

    [Fact]
    public async Task Claims_only_a_closed_network_and_says_why_when_the_server_is_not_in_a_container()
    {
        var (provider, engine) = Start();
        engine.ServerAbsent = true;

        await provider.Settle(cancel);

        provider.Capabilities.Networks.Should().BeEquivalentTo([NetworkAccess.Off]);
        provider.Capabilities.CanLockEgress.Should().BeFalse();
        provider.Note.Should().Be(DockerFailures.NoNetworkText);
        engine.Calls.Should().NotContain(call => call.Contains("/networks", StringComparison.Ordinal));
    }

    [Fact]
    public async Task Claims_only_a_closed_network_and_says_why_when_the_proxy_is_off()
    {
        var (provider, engine) = Start(options => options.EgressPort = 0);

        await provider.Settle(cancel);

        provider.Capabilities.Networks.Should().BeEquivalentTo([NetworkAccess.Off]);
        provider.Note.Should().Be(DockerFailures.NoProxyText);
        engine.Calls.Should().BeEmpty("nothing is asked of the engine when no proxy runs");

        var create = () => provider.Create(Spec(NetworkAccess.Open), cancel);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
    }

    #endregion

    #region Creating

    [Fact]
    public async Task A_sandbox_with_a_network_gets_its_own_internal_network_with_only_the_server_and_a_block_of_eight()
    {
        var (provider, engine) = await Settled();

        var handle = await provider.Create(Spec(NetworkAccess.Allowlist), cancel);

        var network = engine.Networks.Should().ContainSingle().Which.Value;
        network.Name.Should().Be($"drover-net-{DockerRig.IdempotencyKey:N}");
        network.Internal.Should().BeTrue("an internal network has no route to the host or the outside");
        network.Subnet.Should().EndWith("/29").And.StartWith("10.213.");
        network.Members.Should().Equal(FakeDockerEngine.ServerId, engine.Containers[handle.ProviderSandboxId].Id);
        network.Aliases.Should().Equal(ContainerProfile.EgressAlias);

        var container = engine.Containers[handle.ProviderSandboxId];
        container.NetworkMode.Should().Be(network.Name);
        container.Running.Should().BeTrue();
    }

    [Fact]
    public async Task A_sandbox_with_a_network_is_pointed_at_the_proxy_with_its_own_credential_and_nothing_else()
    {
        var (provider, engine) = await Settled();

        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);

        var container = engine.Containers[handle.ProviderSandboxId];
        var proxy = $"http://sbx-{DockerRig.IdempotencyKey:D}:{EgressToken}@drover-egress:8081";
        container.Env.Should().Contain([$"HTTPS_PROXY={proxy}", $"HTTP_PROXY={proxy}", $"https_proxy={proxy}", $"http_proxy={proxy}"]);
        container.Env.Should().Contain("NO_PROXY=localhost,127.0.0.1");
        container.Labels.Values.Should().NotContain(value => value.Contains(EgressToken, StringComparison.Ordinal), "the credential is in the environment only");
        engine.Bodies.Where(entry => entry.Path != "POST /containers/create").Should().OnlyContain(
            entry => !entry.Body.Contains(EgressToken, StringComparison.Ordinal),
            "no other call to the engine carries the credential");
    }

    [Fact]
    public async Task A_closed_sandbox_gets_no_network_and_no_proxy_settings()
    {
        var (provider, engine) = await Settled();

        var handle = await provider.Create(Spec(NetworkAccess.Off), cancel);

        var container = engine.Containers[handle.ProviderSandboxId];
        container.NetworkMode.Should().Be("none");
        container.Env.Should().NotContain(entry => entry.Contains("PROXY", StringComparison.OrdinalIgnoreCase));
        engine.Networks.Should().BeEmpty();
    }

    [Fact]
    public async Task A_network_is_refused_without_the_proxy_credential()
    {
        var (provider, engine) = await Settled();

        var create = () => provider.Create(Spec(NetworkAccess.Open) with { EgressToken = null }, cancel);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.Rejected);
        engine.Containers.Should().BeEmpty();
    }

    [Fact]
    public async Task Two_sandboxes_get_different_blocks_inside_the_operators_range()
    {
        var (provider, engine) = await Settled();

        _ = await provider.Create(Spec(NetworkAccess.Open), cancel);
        _ = await provider.Create(Spec(NetworkAccess.Open) with { IdempotencyKey = Guid.Parse("0193a8f0-0000-7000-8000-000000000004") }, cancel);

        var subnets = engine.Networks.Values.Select(network => network.Subnet).ToList();
        subnets.Should().HaveCount(2).And.OnlyHaveUniqueItems();
        subnets.Should().OnlyContain(subnet => subnet.StartsWith("10.213.", StringComparison.Ordinal) && subnet.EndsWith("/29", StringComparison.Ordinal));
    }

    [Fact]
    public async Task A_failure_making_the_network_is_one_sentence_and_leaves_no_container()
    {
        var (provider, engine) = await Settled();
        engine.FailNetworkCreate = true;

        var create = () => provider.Create(Spec(NetworkAccess.Open), cancel);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Message.Should().Be(DockerFailures.NetworkSetupText);
        engine.Containers.Should().BeEmpty();
    }

    #endregion

    #region Changing a live sandbox

    [Fact]
    public async Task Closed_to_open_makes_the_container_again_around_the_same_volume()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Off), cancel);
        var before = engine.Containers[handle.ProviderSandboxId];

        await provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), EgressToken, cancel);

        var after = engine.Containers.Should().ContainSingle("the old container is gone once the new one runs").Which.Value;
        after.Name.Should().Be(handle.ProviderSandboxId);
        after.Id.Should().NotBe(before.Id);
        after.NetworkMode.Should().Be($"drover-net-{DockerRig.IdempotencyKey:N}");
        after.Running.Should().BeTrue();
        after.Labels.Should().BeEquivalentTo(before.Labels, "the new container keeps the old one's labels, token hash included");
        after.Env.Should().Contain(entry => entry.StartsWith("HTTPS_PROXY=", StringComparison.Ordinal));
        engine.Calls.Count(call => call == "POST /volumes/create").Should().Be(1, "the volume is never made again or removed");
        engine.Calls.Should().NotContain(call => call.StartsWith("DELETE /volumes", StringComparison.Ordinal));
        (await provider.Describe(handle, cancel)).State.Should().Be(ProviderSandboxState.Running);
    }

    [Fact]
    public async Task Open_to_closed_makes_the_container_again_without_a_network_or_proxy_settings_and_removes_the_network()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);

        await provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Off, []), null, cancel);

        var after = engine.Containers.Should().ContainSingle().Which.Value;
        after.NetworkMode.Should().Be("none");
        after.Env.Should().NotContain(entry => entry.Contains("PROXY", StringComparison.OrdinalIgnoreCase));
        after.Env.Should().Contain(entry => entry.StartsWith("HOME=", StringComparison.Ordinal), "the rest of the environment is kept");
        engine.Networks.Should().BeEmpty();
    }

    [Fact]
    public async Task Named_hosts_to_open_changes_nothing_at_docker_because_the_proxy_reads_the_setting()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Allowlist), cancel);
        var before = engine.Calls.Count(call => call == "POST /containers/create");

        await provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), EgressToken, cancel);
        await provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Allowlist, ["example.com"]), EgressToken, cancel);

        engine.Calls.Count(call => call == "POST /containers/create").Should().Be(before);
        engine.Networks.Should().ContainSingle();
    }

    [Fact]
    public async Task A_failed_change_puts_the_old_container_back_and_running()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Off), cancel);
        var before = engine.Containers[handle.ProviderSandboxId];
        engine.FailCreateWithNetworkMode = $"drover-net-{DockerRig.IdempotencyKey:N}";

        var change = () => provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), EgressToken, cancel);

        (await change.Should().ThrowAsync<SandboxProviderException>()).Which.Message.Should().Be(DockerFailures.NetworkSetupText);

        var after = engine.Containers.Should().ContainSingle("no stopped copy is left behind").Which.Value;
        after.Name.Should().Be(handle.ProviderSandboxId);
        after.Id.Should().Be(before.Id, "the old container is the one that is back");
        after.NetworkMode.Should().Be("none");
        after.Running.Should().BeTrue();
    }

    [Fact]
    public async Task A_paused_sandbox_changed_to_open_stays_stopped()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Off), cancel);
        await provider.Pause(handle, cancel);

        await provider.SetNetworkPolicy(handle, new NetworkPolicy(NetworkAccess.Open, []), EgressToken, cancel);

        engine.Containers[handle.ProviderSandboxId].Running.Should().BeFalse();
        engine.Containers[handle.ProviderSandboxId].NetworkMode.Should().StartWith("drover-net-");
    }

    #endregion

    #region Tidying

    [Fact]
    public async Task Destroying_a_sandbox_removes_its_container_volume_and_network()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);

        await provider.Destroy(handle, cancel);

        engine.Containers.Should().BeEmpty();
        engine.Networks.Should().BeEmpty();
        engine.Calls.Should().Contain($"DELETE /volumes/{handle.ProviderSandboxId}");
    }

    [Fact]
    public async Task Start_up_removes_networks_no_sandbox_is_on_and_keeps_the_rest()
    {
        var (provider, engine) = Start();
        var handle = await Make(provider, engine);
        engine.AddNetwork("drover-net-00000000000000000000000000000001", "10.213.0.0/29", FakeDockerEngine.ServerId);
        engine.AddNetwork("drover-net-00000000000000000000000000000002", "10.213.0.8/29");

        await provider.Settle(cancel);

        engine.Networks.Keys.Should().BeEquivalentTo([$"drover-net-{DockerRig.IdempotencyKey:N}"], "only the network a sandbox is on stays");
        engine.Containers.Should().ContainKey(handle.ProviderSandboxId);
    }

    [Fact]
    public async Task Start_up_gives_the_server_back_to_a_network_a_sandbox_is_still_on()
    {
        var (provider, engine) = Start();
        var handle = await Make(provider, engine);
        var network = engine.Networks.Single().Value;
        network.Members.Remove(FakeDockerEngine.ServerId);

        await provider.Settle(cancel);

        network.Members.Should().Contain(FakeDockerEngine.ServerId);
        engine.Containers.Should().ContainKey(handle.ProviderSandboxId);
    }

    [Fact]
    public async Task Resuming_a_sandbox_gives_the_server_back_to_its_network()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);
        await provider.Pause(handle, cancel);
        engine.Networks.Single().Value.Members.Remove(FakeDockerEngine.ServerId);

        _ = await provider.Resume(handle, TimeSpan.FromMinutes(2), cancel);

        engine.Networks.Single().Value.Members.Should().Contain(FakeDockerEngine.ServerId);
    }

    [Fact]
    public async Task A_stopped_sandbox_is_made_again_from_a_rebuilt_image_when_it_resumes_and_keeps_its_settings()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);
        await provider.Pause(handle, cancel);
        var before = engine.Containers[handle.ProviderSandboxId];
        engine.ImageId = "rebuilt-image";

        var resumed = await provider.Resume(handle, TimeSpan.FromMinutes(2), cancel);

        var after = engine.Containers[handle.ProviderSandboxId];
        after.Id.Should().NotBe(before.Id);
        after.ImageId.Should().Be("rebuilt-image");
        after.Running.Should().BeTrue();
        after.Env.Should().Equal(before.Env, "its proxy setting and the rest of its environment stay");
        after.Labels.Should().BeEquivalentTo(before.Labels, "its space, group and token stay");
        after.NetworkMode.Should().Be(before.NetworkMode);
        engine.Containers.Should().HaveCount(1, "the old container is removed");
        resumed.WasPaused.Should().BeTrue();
        _ = await provider.Describe(handle, cancel);
    }

    [Fact]
    public async Task A_stopped_sandbox_whose_image_is_current_is_only_started()
    {
        var (provider, engine) = await Settled();
        var handle = await provider.Create(Spec(NetworkAccess.Open), cancel);
        await provider.Pause(handle, cancel);
        var before = engine.Containers[handle.ProviderSandboxId].Id;

        _ = await provider.Resume(handle, TimeSpan.FromMinutes(2), cancel);

        engine.Containers[handle.ProviderSandboxId].Id.Should().Be(before);
        engine.Calls.Should().NotContain(call => call.Contains("/rename", StringComparison.Ordinal));
    }

    #endregion

    #region Subnets

    [Fact]
    public void The_pool_takes_the_first_free_block_from_a_start_set_by_the_key()
    {
        var key = Guid.Parse("0193a8f0-0000-7000-8000-000000000003");
        var first = SubnetPool.Next("10.213.0.0/16", key, []);

        first.Should().NotBeNull();
        SubnetPool.Next("10.213.0.0/16", key, [first!]).Should().NotBe(first, "a used block is skipped");
    }

    [Fact]
    public void The_pool_says_so_when_every_block_is_used()
    {
        var all = Enumerable.Range(0, 32).Select(block => $"10.9.9.{block * 8}/29").ToList();

        SubnetPool.Next("10.9.9.0/24", Guid.NewGuid(), all).Should().BeNull();
        SubnetPool.Next("10.9.9.0/24", Guid.NewGuid(), all[..^1]).Should().Be("10.9.9.248/29");
    }

    [Theory]
    [InlineData("10.213.0.0/16", true)]
    [InlineData("10.0.0.0/8", true)]
    [InlineData("10.213.0.0/25", false)]
    [InlineData("10.213.0.0/7", false)]
    [InlineData("10.213.1.0/16", false)]
    [InlineData("fd00::/64", false)]
    [InlineData("not a block", false)]
    public void Reads_only_ipv4_blocks_that_start_on_their_own_boundary(string text, bool valid) =>
        SubnetPool.TryParse(text, out _).Should().Be(valid);

    #endregion

    #region Private Methods

    private static (DockerSandboxProvider Provider, FakeDockerEngine Engine) Start(Action<DockerOptions>? configure = null)
    {
        FakeDockerEngine engine = new();
        var nothing = new RecordedFixture { Provenance = "hand-written", Note = "hand-written: no answers.", Exchanges = [] };
        var provider = DockerRig.Provider(
            new EngineClients(new FixtureHttpClientFactory(engine)),
            new RecordedExecConnector(nothing),
            options =>
            {
                options.EgressPort = 8081;
                options.ServerContainer = FakeDockerEngine.ServerName;
                configure?.Invoke(options);
            });

        return (provider, engine);
    }

    private static async Task<(DockerSandboxProvider Provider, FakeDockerEngine Engine)> Settled()
    {
        var started = Start();
        await started.Provider.Settle(cancel);

        return started;
    }

    private static async Task<SandboxHandle> Make(DockerSandboxProvider provider, FakeDockerEngine engine)
    {
        await provider.Settle(cancel);

        return await provider.Create(Spec(NetworkAccess.Open), cancel);
    }

    private static SandboxSpec Spec(NetworkAccess access) =>
        DockerRig.Spec() with
        {
            Network = new NetworkPolicy(access, []),
            EgressToken = access is NetworkAccess.Off ? null : EgressToken,
        };

    #endregion
}
