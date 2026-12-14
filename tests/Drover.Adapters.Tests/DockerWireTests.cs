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
    public void Distinct_sandbox_rows_in_one_space_use_distinct_containers_home_volumes_and_networks()
    {
        var first = DockerRig.Spec();
        var second = first with { IdempotencyKey = Guid.NewGuid(), SharingGroupId = Guid.NewGuid() };
        var firstName = ContainerProfile.NameFor(first.IdempotencyKey);
        var secondName = ContainerProfile.NameFor(second.IdempotencyKey);
        var options = new DockerOptions { Image = DockerRig.Image };
        var firstContainer = ContainerProfile.Build(first, options, firstName, "hash");
        var secondContainer = ContainerProfile.Build(second, options, secondName, "hash");

        secondName.Should().NotBe(firstName);
        ContainerProfile.NetworkFor(secondName).Should().NotBe(ContainerProfile.NetworkFor(firstName));
        firstContainer.HostConfig.Mounts.Single().Source.Should().Be(firstName);
        secondContainer.HostConfig.Mounts.Single().Source.Should().Be(secondName);
        ContainerProfile.BuildVolume(second, secondName, secondContainer).Labels[SandboxMetadata.Group]
            .Should().Be(second.SharingGroupId.ToString("D"));
    }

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
    public async Task Refuses_a_desktop_without_asking_the_engine_when_no_desktop_image_is_set()
    {
        var rig = DockerRig.Start("refuses_what_it_does_not_claim", options => options.DesktopImage = string.Empty);

        var create = () => rig.Subject.Provider.Create(rig.Subject.Spec with { Desktop = true }, TestContext.Current.CancellationToken);

        (await create.Should().ThrowAsync<SandboxProviderException>()).Which.Failure.Should().Be(SandboxFailure.NotSupported);
        rig.Handler.Requests.Should().BeEmpty();
    }

    [Fact]
    public void No_desktop_is_claimed_with_an_empty_desktop_image()
    {
        DockerRig.Claims().Desktop.Should().BeTrue("the default image name offers a screen");
        DockerRig.Claims(options => options.DesktopImage = string.Empty).Desktop.Should().BeFalse();
        DockerRig.Claims(options => options.DesktopImage = "  ").Desktop.Should().BeFalse();
    }

    [Fact]
    public async Task A_missing_desktop_image_says_to_build_it_and_makes_nothing()
    {
        var fixture = RecordedFixture.Parse(
            """
            {
              "provenance": "hand-written",
              "note": "hand-written: the engine does not have the desktop image.",
              "exchanges": [
                { "method": "GET", "path": "/images/drover-sandbox-desktop:local/json", "status": 404, "body": { "message": "No such image: drover-sandbox-desktop:local" } }
              ]
            }
            """);
        var rig = DockerRig.Start(fixture);

        var create = () => rig.Subject.Provider.Create(rig.Subject.DesktopSpec!, TestContext.Current.CancellationToken);

        var thrown = await create.Should().ThrowAsync<SandboxProviderException>();
        thrown.Which.Failure.Should().Be(SandboxFailure.Rejected);
        thrown.Which.Message.Should().Be("The desktop sandbox image is not built yet. Run docker compose up --build.");
        rig.Handler.Requests.Should().ContainSingle("no volume and no container are made without the image");
    }

    [Fact]
    public async Task A_desktop_sandbox_uses_the_desktop_image_and_memory_with_the_same_hardening()
    {
        var desktop = DockerRig.Start("has_the_desktop_tools");
        var plain = DockerRig.Start("creates_with_metadata");

        await desktop.Subject.Provider.Create(desktop.Subject.DesktopSpec!, TestContext.Current.CancellationToken);
        await plain.Subject.Provider.Create(plain.Subject.Spec, TestContext.Current.CancellationToken);

        var screen = CreateBody(desktop);
        var host = screen.GetProperty("HostConfig");
        var other = CreateBody(plain).GetProperty("HostConfig");

        screen.GetProperty("Image").GetString().Should().Be(DockerRig.DesktopImage);
        screen.GetProperty("User").GetString().Should().Be("user");
        host.GetProperty("Memory").GetInt64().Should().Be(4096L * 1024 * 1024);
        host.GetProperty("MemorySwap").GetInt64().Should().Be(4096L * 1024 * 1024);
        host.GetProperty("ShmSize").GetInt64().Should().Be(512L * 1024 * 1024);
        other.TryGetProperty("ShmSize", out _).Should().BeFalse("a plain sandbox keeps the engine's default");
        var loosened = new[] { "Memory", "MemorySwap", "ShmSize" };

        foreach (var property in other.EnumerateObject().Where(property => !loosened.Contains(property.Name)))
        {
            host.GetProperty(property.Name).GetRawText().Should().Be(property.Value.GetRawText(), $"{property.Name} is not loosened for a desktop");
        }

        host.EnumerateObject().Select(property => property.Name).Except(other.EnumerateObject().Select(property => property.Name))
            .Should().BeEquivalentTo(["ShmSize"], "a desktop adds nothing but its shared memory");
    }

    [Fact]
    public async Task No_port_is_published_for_a_desktop()
    {
        var rig = DockerRig.Start("has_the_desktop_tools");

        await rig.Subject.Provider.Create(rig.Subject.DesktopSpec!, TestContext.Current.CancellationToken);

        var body = CreateBody(rig);
        var host = body.GetProperty("HostConfig");

        host.TryGetProperty("PortBindings", out var bindings).Should().BeFalse(bindings.ToString());
        body.TryGetProperty("ExposedPorts", out _).Should().BeFalse();
        host.GetProperty("NetworkMode").GetString().Should().Be("none");
    }

    [Fact]
    public async Task A_size_sets_the_containers_cores_and_memory()
    {
        var rig = DockerRig.Start("creates_with_metadata");

        await rig.Subject.Provider.Create(rig.Subject.Spec with { Cpu = 3, MemoryMb = 3000 }, TestContext.Current.CancellationToken);

        var host = CreateBody(rig).GetProperty("HostConfig");

        host.GetProperty("NanoCpus").GetInt64().Should().Be(3_000_000_000);
        host.GetProperty("Memory").GetInt64().Should().Be(3000L * 1024 * 1024);
        host.GetProperty("MemorySwap").GetInt64().Should().Be(3000L * 1024 * 1024);
    }

    [Fact]
    public async Task A_desktop_never_gets_less_memory_than_the_desktop_floor()
    {
        var small = DockerRig.Start("has_the_desktop_tools");
        var large = DockerRig.Start("has_the_desktop_tools");

        await small.Subject.Provider.Create(small.Subject.DesktopSpec! with { MemoryMb = 1024 }, TestContext.Current.CancellationToken);
        await large.Subject.Provider.Create(large.Subject.DesktopSpec! with { MemoryMb = 8192 }, TestContext.Current.CancellationToken);

        CreateBody(small).GetProperty("HostConfig").GetProperty("Memory").GetInt64().Should().Be(4096L * 1024 * 1024, "the desktop needs its floor");
        CreateBody(large).GetProperty("HostConfig").GetProperty("Memory").GetInt64().Should().Be(8192L * 1024 * 1024);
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
