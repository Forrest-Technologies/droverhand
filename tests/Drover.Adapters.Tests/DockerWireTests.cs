namespace Drover.Adapters.Tests;

/// <summary>
/// What the Docker adapter sends the engine, and what it refuses before sending anything. The conformance suite proves
/// behavior; these prove the request bodies and the exec programs, which the recorded answers do not check.
/// </summary>
public sealed class DockerWireTests
{
    #region Private Fields

    private static readonly byte[] token = Encoding.UTF8.GetBytes(DockerRig.Token);

    #endregion

    #region Container Hardening

    [Fact]
    public async Task Creates_a_container_with_every_hardening_setting()
    {
        var rig = DockerRig.Start("creates_with_metadata");

        await rig.Subject.Provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        var body = CreateBody(rig);
        var host = body.GetProperty("HostConfig");

        body.GetProperty("User").GetString().Should().Be("user", "the sandbox never runs as root");
        body.GetProperty("Image").GetString().Should().Be(DockerRig.Image);
        host.GetProperty("CapDrop").EnumerateArray().Select(item => item.GetString()).Should().Equal("ALL");
        host.GetProperty("SecurityOpt").EnumerateArray().Select(item => item.GetString()).Should().Equal("no-new-privileges");
        host.GetProperty("ReadonlyRootfs").GetBoolean().Should().BeTrue();
        host.GetProperty("Privileged").GetBoolean().Should().BeFalse();
        host.GetProperty("NetworkMode").GetString().Should().Be("none");
        host.GetProperty("Init").GetBoolean().Should().BeTrue("a process that leaves children behind must not leave zombies");
        host.GetProperty("Tmpfs").EnumerateObject().Select(entry => entry.Name).Should().BeEquivalentTo("/tmp", "/run");
        host.GetProperty("RestartPolicy").GetProperty("Name").GetString().Should().Be("no");
    }

    [Fact]
    public async Task Limits_memory_processes_and_processor_time()
    {
        var rig = DockerRig.Start("creates_with_metadata", options =>
        {
            options.MemoryMb = 512;
            options.Cpus = 1.5;
            options.PidsLimit = 200;
        });

        await rig.Subject.Provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        var host = CreateBody(rig).GetProperty("HostConfig");

        host.GetProperty("Memory").GetInt64().Should().Be(512L * 1024 * 1024);
        host.GetProperty("MemorySwap").GetInt64().Should().Be(512L * 1024 * 1024, "no swap, so the memory limit is the limit");
        host.GetProperty("NanoCpus").GetInt64().Should().Be(1_500_000_000);
        host.GetProperty("PidsLimit").GetInt32().Should().Be(200);
    }

    [Fact]
    public async Task Mounts_only_its_own_volume_and_never_a_host_path_or_the_engine_socket()
    {
        var rig = DockerRig.Start("creates_with_metadata");

        await rig.Subject.Provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        var body = CreateBody(rig);
        var mount = body.GetProperty("HostConfig").GetProperty("Mounts").EnumerateArray().Should().ContainSingle().Which;

        mount.GetProperty("Type").GetString().Should().Be("volume");
        mount.GetProperty("Source").GetString().Should().Be(DockerRig.ContainerName);
        mount.GetProperty("Target").GetString().Should().Be("/home/user");
        body.GetProperty("HostConfig").TryGetProperty("Binds", out _).Should().BeFalse();
        body.GetRawText().Should().NotContain("docker.sock");
        rig.Handler.Requests.Select(request => request.Body).Should().OnlyContain(text => !text.Contains("docker.sock"));
    }

    [Fact]
    public async Task Makes_the_volume_first_with_the_group_labels()
    {
        var rig = DockerRig.Start("creates_with_metadata");

        await rig.Subject.Provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        var order = rig.Handler.Requests.Select(request => $"{request.Method.Method} {request.Uri.AbsolutePath}").ToList();
        var volume = rig.Handler.Requests.Single(request => request.Uri.AbsolutePath == "/volumes/create").Json;

        order.IndexOf("POST /volumes/create").Should().BeLessThan(order.IndexOf("POST /containers/create"));
        volume.GetProperty("Name").GetString().Should().Be(DockerRig.ContainerName);
        volume.GetProperty("Labels").GetProperty("drover.space").GetString().Should().Be(DockerRig.SpaceId.ToString("D"));
        volume.GetProperty("Labels").GetProperty("drover.group").GetString().Should().Be(DockerRig.SharingGroupId.ToString("D"));
    }

    [Fact]
    public async Task Labels_the_container_with_the_space_and_group_and_stores_only_a_hash_of_the_token()
    {
        var rig = DockerRig.Start("creates_with_metadata");

        var handle = await rig.Subject.Provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        var labels = CreateBody(rig).GetProperty("Labels");

        labels.GetProperty("drover.space").GetString().Should().Be(DockerRig.SpaceId.ToString("D"));
        labels.GetProperty("drover.group").GetString().Should().Be(DockerRig.SharingGroupId.ToString("D"));
        labels.GetProperty("drover.token").GetString().Should().Be(Convert.ToHexStringLower(SHA256.HashData(token)));
        rig.Handler.Requests.Select(request => request.Body).Should().OnlyContain(
            text => !text.Contains(handle.AccessToken),
            "the token itself is never sent to the engine");
        handle.ProviderSandboxId.Should().Be(DockerRig.ContainerName);
    }

    [Fact]
    public async Task Names_a_stronger_runtime_only_when_the_operator_sets_one()
    {
        var plain = DockerRig.Start("creates_with_metadata");
        var strong = DockerRig.Start("creates_with_metadata", options => options.Runtime = "runsc");

        await plain.Subject.Provider.Create(plain.Subject.Spec, TestContext.Current.CancellationToken);
        await strong.Subject.Provider.Create(strong.Subject.Spec, TestContext.Current.CancellationToken);

        CreateBody(plain).GetProperty("HostConfig").TryGetProperty("Runtime", out _).Should().BeFalse("the engine's default runtime is used");
        CreateBody(strong).GetProperty("HostConfig").GetProperty("Runtime").GetString().Should().Be("runsc");
    }

    #endregion

    #region Refusals Before Any Call

    [Fact]
    public async Task Refuses_a_desktop_without_asking_the_engine()
    {
        var rig = DockerRig.Start("refuses_what_it_does_not_claim");

        var create = () => rig.Subject.Provider.Create(rig.Subject.Spec with { Desktop = true }, TestContext.Current.CancellationToken);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        rig.Handler.Requests.Should().BeEmpty();
    }

    [Theory]
    [InlineData(NetworkAccess.Open)]
    [InlineData(NetworkAccess.Allowlist)]
    public async Task Refuses_a_network_other_than_off_without_changing_anything(NetworkAccess access)
    {
        var rig = DockerRig.Start("refuses_what_it_does_not_claim");
        var spec = rig.Subject.Spec with { Network = new NetworkPolicy(access, ["example.com"]) };

        var create = () => rig.Subject.Provider.Create(spec, TestContext.Current.CancellationToken);
        var set = () => rig.Subject.Provider.SetNetworkPolicy(DockerRig.Handle(), new NetworkPolicy(access, ["example.com"]), TestContext.Current.CancellationToken);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        (await set.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        rig.Handler.Requests.Should().OnlyContain(request => request.Method == HttpMethod.Get, "a refusal may only read");
    }

    [Theory]
    [InlineData("")]
    [InlineData("not-a-sandbox")]
    [InlineData("../containers/drover-0193a8f0000070008000000000000003")]
    [InlineData("drover-0193a8f0000070008000000000000003/exec")]
    [InlineData("drover-0193A8F0000070008000000000000003")]
    [InlineData("drover-0193a8f000007000800000000000000")]
    public async Task Refuses_a_handle_whose_name_is_not_one_it_makes_before_any_call(string name)
    {
        var rig = DockerRig.Start("refuses_what_it_does_not_claim");
        var handle = DockerRig.Handle() with { ProviderSandboxId = name };

        var describe = () => rig.Subject.Provider.Describe(handle, TestContext.Current.CancellationToken);
        var destroy = () => rig.Subject.Provider.Destroy(handle, TestContext.Current.CancellationToken);

        (await describe.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.HandleMismatch);
        (await destroy.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.HandleMismatch);
        rig.Handler.Requests.Should().BeEmpty("a name that is not ours never reaches the engine");
    }

    #endregion

    #region Commands

    [Fact]
    public async Task Runs_the_program_as_separate_arguments_that_no_shell_parses()
    {
        var rig = DockerRig.Start("passes_stdin_environment_and_folder");
        var provider = rig.Subject.Provider;
        var handle = await provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        await foreach (var _ in provider.Run(handle, new CommandRequest { Program = "/bin/cat", StandardInput = SandboxProviderConformance.InputContent }, TestContext.Current.CancellationToken))
        {
        }

        var exec = rig.Handler.Requests.First(request => request.Uri.AbsolutePath.EndsWith("/exec", StringComparison.Ordinal)).Json;
        var command = exec.GetProperty("Cmd").EnumerateArray().Select(item => item.GetString()).ToList();

        command.Take(4).Should().Equal("setsid", "-w", "bash", "-c");
        command[^1].Should().Be("/bin/cat", "the program is its own argument, never part of the script text");
        exec.GetProperty("AttachStdin").GetBoolean().Should().BeTrue();
        exec.GetProperty("Tty").GetBoolean().Should().BeFalse();
    }

    [Fact]
    public async Task Writes_standard_input_byte_for_byte()
    {
        var rig = DockerRig.Start("passes_stdin_environment_and_folder");
        var provider = rig.Subject.Provider;
        var handle = await provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);

        await foreach (var _ in provider.Run(handle, new CommandRequest { Program = "/bin/cat", StandardInput = SandboxProviderConformance.InputContent }, TestContext.Current.CancellationToken))
        {
        }

        rig.Connector.Started().First(exec => exec.Input.Length > 0).Input.Should().Equal(SandboxProviderConformance.InputContent);
    }

    [Fact]
    public async Task Passes_the_environment_and_folder_to_the_exec()
    {
        var rig = DockerRig.Start("passes_stdin_environment_and_folder");
        var provider = rig.Subject.Provider;
        var handle = await provider.Create(rig.Subject.Spec, TestContext.Current.CancellationToken);
        var request = new CommandRequest
        {
            Program = "/usr/bin/printenv",
            Arguments = ["DROVER_PROBE"],
            Environment = new Dictionary<string, string> { ["DROVER_PROBE"] = SandboxProviderConformance.ProbeValue },
        };

        await foreach (var _ in provider.Run(handle, request, TestContext.Current.CancellationToken))
        {
        }

        var execs = rig.Handler.Requests.Where(call => call.Uri.AbsolutePath.EndsWith("/exec", StringComparison.Ordinal)).Select(call => call.Json);
        var printed = execs.First(exec => exec.GetProperty("Cmd").EnumerateArray().Any(item => item.GetString() == "/usr/bin/printenv"));

        printed.GetProperty("Env").EnumerateArray().Select(item => item.GetString())
            .Should().Contain($"DROVER_PROBE={SandboxProviderConformance.ProbeValue}");
    }

    #endregion

    #region Request Reading

    private static JsonElement CreateBody(DockerRigged rig) =>
        rig.Handler.Requests.Single(request => request.Uri.AbsolutePath == "/containers/create").Json;

    #endregion
}
