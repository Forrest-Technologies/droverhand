namespace Drover.Adapters.Tests;

/// <summary>
/// The gate's allow-list for the bodies the Docker adapter sends. The first tests take the adapter's own bodies, so a
/// change to what the adapter sends that the gate would refuse fails here and not on a person's first sandbox. The rest
/// change one thing in a good body and expect a refusal.
/// </summary>
public sealed class EngineGateBodyTests
{
    #region Private Fields

    private static readonly GateSettings settings = new() { Images = [DockerRig.Image] };

    private static readonly string name = DockerRig.ContainerName;

    private static readonly string networkName = ContainerProfile.NetworkFor(DockerRig.ContainerName);

    #endregion

    #region What the adapter sends

    [Theory]
    [InlineData(NetworkAccess.Off)]
    [InlineData(NetworkAccess.Allowlist)]
    [InlineData(NetworkAccess.Open)]
    public void The_adapters_container_body_passes(NetworkAccess access) =>
        BodyRules.ContainerCreate(Create(access), name, settings).Should().BeNull();

    [Fact]
    public void The_adapter_lets_tmp_run_programs_and_never_honor_setuid_or_devices()
    {
        var tmp = Host(JsonNode.Parse(Create(NetworkAccess.Off))!.AsObject())["Tmpfs"]!["/tmp"]!.GetValue<string>().Split(',');

        tmp.Should().Contain(["exec", "nosuid", "nodev"]);
    }

    [Theory]
    [InlineData(NetworkAccess.Off)]
    [InlineData(NetworkAccess.Allowlist)]
    [InlineData(NetworkAccess.Open)]
    public void The_adapters_desktop_container_body_passes_with_its_size_image_and_shared_memory(NetworkAccess access)
    {
        var spec = DockerRig.Spec() with
        {
            Desktop = true,
            Cpu = 3,
            MemoryMb = 6144,
            Network = new NetworkPolicy(access, []),
            EgressToken = access is NetworkAccess.Off ? null : "token",
        };
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, EgressPort = 8081 };
        var body = EngineClient.Serialize(ContainerProfile.Build(spec, options, name, "hash"));
        var json = JsonNode.Parse(body)!.AsObject();

        json["Image"]!.GetValue<string>().Should().Be(options.DesktopImage);
        Host(json)["ShmSize"].Should().NotBeNull();
        Host(json)["NanoCpus"]!.GetValue<long>().Should().Be(3_000_000_000);
        BodyRules.ContainerCreate(body, name, new GateSettings()).Should().BeNull();
    }

    [Fact]
    public void The_adapters_remade_desktop_container_body_passes_and_keeps_its_size()
    {
        var gib = 1024L * 1024 * 1024;
        var old = new ContainerReply(
            "id",
            $"/{name}",
            null,
            new ContainerConfig(new Dictionary<string, string> { ["drover.managed"] = "true" }, ["HOME=/home/user"], "drover-sandbox-desktop:local"),
            new InspectedHostConfig("none", 6 * gib, 3_000_000_000, gib / 2));
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, EgressPort = 8081 };

        var body = EngineClient.Serialize(ContainerProfile.Rebuild(old, options, name, DockerRig.IdempotencyKey, "token"));
        var json = JsonNode.Parse(body)!.AsObject();

        json["Image"]!.GetValue<string>().Should().Be("drover-sandbox-desktop:local");
        Host(json)["Memory"]!.GetValue<long>().Should().Be(6 * gib);
        Host(json)["NanoCpus"]!.GetValue<long>().Should().Be(3_000_000_000);
        Host(json)["ShmSize"]!.GetValue<long>().Should().Be(gib / 2);
        BodyRules.ContainerCreate(body, name, new GateSettings()).Should().BeNull();
    }

    [Fact]
    public void A_shared_memory_size_above_the_ceiling_or_not_a_number_is_refused()
    {
        var spec = DockerRig.Spec() with { Desktop = true };
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image };
        var good = EngineClient.Serialize(ContainerProfile.Build(spec, options, name, "hash"));
        var defaults = new GateSettings();

        BodyRules.ContainerCreate(Mutated(good, body => Host(body)["ShmSize"] = defaults.MaxMemoryBytes + 1), name, defaults).Should().NotBeNull();
        BodyRules.ContainerCreate(Mutated(good, body => Host(body)["ShmSize"] = "64m"), name, defaults).Should().NotBeNull();
        BodyRules.ContainerCreate(Mutated(good, body => Host(body)["ShmSize"] = 0), name, defaults).Should().NotBeNull();
    }

    [Fact]
    public void The_adapters_container_body_passes_with_the_operators_runtime_and_limits()
    {
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, Runtime = "runsc", MemoryMb = 4096, Cpus = 3.5, PidsLimit = 512 };
        var body = EngineClient.Serialize(ContainerProfile.Build(DockerRig.Spec(), options, name, "hash"));

        BodyRules.ContainerCreate(body, name, new GateSettings { Images = [DockerRig.Image], Runtime = "runsc" }).Should().BeNull();
    }

    [Fact]
    public void The_adapters_remade_container_body_passes()
    {
        var old = new ContainerReply(
            "id",
            $"/{name}",
            null,
            new ContainerConfig(new Dictionary<string, string> { ["drover.managed"] = "true" }, ["HOME=/home/user", "PATH=/usr/bin", "HTTPS_PROXY=x"], DockerRig.Image));
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, EgressPort = 8081 };

        var closed = EngineClient.Serialize(ContainerProfile.Rebuild(old, options, name, DockerRig.IdempotencyKey, null));
        var networked = EngineClient.Serialize(ContainerProfile.Rebuild(old, options, name, DockerRig.IdempotencyKey, "token"));

        BodyRules.ContainerCreate(closed, name, settings).Should().BeNull();
        BodyRules.ContainerCreate(networked, name, settings).Should().BeNull();
    }

    [Fact]
    public void The_adapters_other_bodies_pass()
    {
        var exec = EngineClient.Serialize(new ExecCreateRequest(true, true, true, false, "/home/user/work", ["A=b"], ["bash", "-c", "ls"]));
        var volume = Volume();
        var network = EngineClient.Serialize(new CreateNetworkRequest(
            networkName,
            "bridge",
            Internal: true,
            new Dictionary<string, string> { ["drover.managed"] = "true", ["drover.key"] = DockerRig.IdempotencyKey.ToString("D") },
            new NetworkIpam([new IpamBlock("10.213.4.8/29")])));
        var connect = EngineClient.Serialize(new ConnectNetworkRequest(new string('a', 64), new EndpointSettings([ContainerProfile.EgressAlias])));
        var disconnect = EngineClient.Serialize(new DisconnectNetworkRequest(new string('a', 64), Force: true));

        BodyRules.ExecCreate(exec, settings).Should().BeNull();
        BodyRules.VolumeCreate(volume).Should().BeNull();
        BodyRules.NetworkCreate(network).Should().BeNull();
        BodyRules.NetworkConnect(connect, settings).Should().BeNull();
        BodyRules.NetworkDisconnect(disconnect).Should().BeNull();
    }

    #endregion

    #region Container create refusals

    public static TheoryData<string, Action<JsonObject>> ContainerMutations() =>
        new()
        {
            { "privileged", body => Host(body)["Privileged"] = true },
            { "cap add", body => Host(body)["CapAdd"] = new JsonArray("SYS_ADMIN") },
            { "cap add in other case", body => Host(body)["capadd"] = new JsonArray("SYS_ADMIN") },
            { "cap drop empty", body => Host(body)["CapDrop"] = new JsonArray() },
            { "cap drop one", body => Host(body)["CapDrop"] = new JsonArray("NET_RAW") },
            { "cap drop all and more", body => Host(body)["CapDrop"] = new JsonArray("ALL", "NET_RAW") },
            { "no cap drop", body => Host(body).Remove("CapDrop") },
            { "seccomp off", body => Host(body)["SecurityOpt"] = new JsonArray("seccomp=unconfined") },
            { "extra security option", body => Host(body)["SecurityOpt"] = new JsonArray("no-new-privileges", "apparmor=unconfined") },
            { "writable root", body => Host(body)["ReadonlyRootfs"] = false },
            { "root left out", body => Host(body).Remove("ReadonlyRootfs") },
            { "host network", body => Host(body)["NetworkMode"] = "host" },
            { "default bridge", body => Host(body)["NetworkMode"] = "bridge" },
            { "another container's network", body => Host(body)["NetworkMode"] = "container:abc" },
            { "another sandbox's network", body => Host(body)["NetworkMode"] = "drover-net-00000000000000000000000000000001" },
            { "network mode as a number", body => Host(body)["NetworkMode"] = 1 },
            { "host pid", body => Host(body)["PidMode"] = "host" },
            { "host ipc", body => Host(body)["IpcMode"] = "host" },
            { "host user namespace", body => Host(body)["UsernsMode"] = "host" },
            { "host uts", body => Host(body)["UTSMode"] = "host" },
            { "host cgroup namespace", body => Host(body)["CgroupnsMode"] = "host" },
            { "devices", body => Host(body)["Devices"] = new JsonArray() },
            { "binds", body => Host(body)["Binds"] = new JsonArray("/:/host") },
            { "volumes from", body => Host(body)["VolumesFrom"] = new JsonArray("other") },
            { "sysctls", body => Host(body)["Sysctls"] = new JsonObject { ["net.ipv4.ip_forward"] = "1" } },
            { "published ports", body => Host(body)["PortBindings"] = new JsonObject() },
            { "links", body => Host(body)["Links"] = new JsonArray() },
            { "runtime not configured", body => Host(body)["Runtime"] = "runc" },
            { "runtime null", body => Host(body)["Runtime"] = null },
            { "root user", body => body["User"] = "root" },
            { "user zero", body => body["User"] = "0" },
            { "user zero zero", body => body["User"] = "0:0" },
            { "no user", body => body.Remove("User") },
            { "empty user", body => body["User"] = string.Empty },
            { "another image", body => body["Image"] = "alpine:latest" },
            { "image in other case", body => body["Image"] = DockerRig.Image.ToUpperInvariant() },
            { "entrypoint", body => body["Entrypoint"] = new JsonArray("sh") },
            { "extra top level key", body => body["Domainname"] = "x" },
            { "top level key in other case", body => body["image"] = "alpine" },
            { "bind mount", body => Mount(body)["Type"] = "bind" },
            { "mount of another volume", body => Mount(body)["Source"] = "drover-00000000000000000000000000000009" },
            { "mount of a host path", body => Mount(body)["Source"] = "/" },
            { "mount at another place", body => Mount(body)["Target"] = "/" },
            { "mount options", body => Mount(body)["BindOptions"] = new JsonObject() },
            { "two mounts", body => Host(body)["Mounts"]!.AsArray().Add(new JsonObject { ["Type"] = "volume", ["Source"] = name, ["Target"] = "/other" }) },
            { "no mounts", body => Host(body)["Mounts"] = new JsonArray() },
            { "no memory limit", body => Host(body).Remove("Memory") },
            { "zero memory limit", body => Host(body)["Memory"] = 0 },
            { "memory above the ceiling", body => Host(body)["Memory"] = settings.MaxMemoryBytes + 1 },
            { "swap different from memory", body => Host(body)["MemorySwap"] = -1 },
            { "cpu above the ceiling", body => Host(body)["NanoCpus"] = settings.MaxNanoCpus + 1 },
            { "no cpu limit", body => Host(body).Remove("NanoCpus") },
            { "negative process limit", body => Host(body)["PidsLimit"] = -1 },
            { "process limit above the ceiling", body => Host(body)["PidsLimit"] = settings.MaxPids + 1 },
            { "memory as text", body => Host(body)["Memory"] = "1000" },
            { "memory as a fraction", body => Host(body)["Memory"] = 1.5 },
            { "run that runs programs", body => Host(body)["Tmpfs"] = new JsonObject { ["/tmp"] = "rw,exec,nosuid,nodev", ["/run"] = "rw,exec,nosuid,nodev" } },
            { "tmp that honors setuid", body => Host(body)["Tmpfs"] = new JsonObject { ["/tmp"] = "rw,exec,suid,nodev" } },
            { "tmpfs with suid", body => Host(body)["Tmpfs"] = new JsonObject { ["/tmp"] = "rw,suid,nodev" } },
            { "tmpfs somewhere else", body => Host(body)["Tmpfs"] = new JsonObject { ["/etc"] = "rw,nosuid,nodev" } },
            { "restart always", body => Host(body)["RestartPolicy"] = new JsonObject { ["Name"] = "always" } },
            { "label that is not ours", body => body["Labels"]!["com.docker.compose.project"] = "x" },
            { "host config missing", body => body.Remove("HostConfig") },
            { "host config as an array", body => body["HostConfig"] = new JsonArray() },
            { "env as an object", body => body["Env"] = new JsonObject() },
            { "cmd with a number", body => body["Cmd"] = new JsonArray(1) },
        };

    [Theory]
    [MemberData(nameof(ContainerMutations))]
    public void A_container_body_that_differs_in_one_way_is_refused(string why, Action<JsonObject> change)
    {
        var body = Mutated(Create(NetworkAccess.Open), change);

        BodyRules.ContainerCreate(body, name, settings).Should().NotBeNull(why);
    }

    [Fact]
    public void A_container_may_have_a_network_only_when_it_is_its_own()
    {
        var own = Mutated(Create(NetworkAccess.Off), body => Host(body)["NetworkMode"] = networkName);

        BodyRules.ContainerCreate(own, name, settings).Should().BeNull();
    }

    [Fact]
    public void A_container_created_under_another_name_cannot_use_a_volume_or_network_of_this_one()
    {
        var other = $"drover-{new string('b', 32)}";

        BodyRules.ContainerCreate(Create(NetworkAccess.Open), other, settings).Should().NotBeNull();
    }

    [Fact]
    public void A_duplicate_key_is_refused_wherever_it_is()
    {
        var good = Encoding.UTF8.GetString(Create(NetworkAccess.Off));
        var top = good.Replace("\"User\":\"user\"", "\"User\":\"user\",\"User\":\"root\"", StringComparison.Ordinal);
        var nested = good.Replace("\"Privileged\":false", "\"Privileged\":true,\"Privileged\":false", StringComparison.Ordinal);

        top.Should().NotBe(good);
        nested.Should().NotBe(good);
        BodyRules.ContainerCreate(Encoding.UTF8.GetBytes(top), name, settings).Should().NotBeNull();
        BodyRules.ContainerCreate(Encoding.UTF8.GetBytes(nested), name, settings).Should().NotBeNull();
    }

    [Theory]
    [InlineData("")]
    [InlineData("not json")]
    [InlineData("[]")]
    [InlineData("null")]
    [InlineData("{")]
    [InlineData("{\"Image\":\"x\",}")]
    [InlineData("{/*c*/}")]
    public void Text_that_is_not_one_json_object_is_refused(string text) =>
        BodyRules.ContainerCreate(Encoding.UTF8.GetBytes(text), name, settings).Should().NotBeNull();

    [Fact]
    public void A_body_nested_deeper_than_the_shapes_are_is_refused()
    {
        var deep = $"{{\"Image\":\"{DockerRig.Image}\",\"Labels\":{string.Concat(Enumerable.Repeat("{\"a\":", 20))}1{new string('}', 20)}}}";

        BodyRules.ContainerCreate(Encoding.UTF8.GetBytes(deep), name, settings).Should().NotBeNull();
    }

    #endregion

    #region Other refusals

    [Theory]
    [InlineData("Privileged", true)]
    public void An_exec_that_is_privileged_is_refused(string key, bool value) =>
        BodyRules.ExecCreate(Mutated(Exec(), body => body[key] = value), settings).Should().NotBeNull();

    [Theory]
    [InlineData("root")]
    [InlineData("0")]
    [InlineData("")]
    [InlineData("0:0")]
    [InlineData("nobody")]
    public void An_exec_as_any_user_but_an_allowed_one_is_refused(string user) =>
        BodyRules.ExecCreate(Mutated(Exec(), body => body["User"] = user), settings).Should().NotBeNull();

    [Fact]
    public void An_exec_may_name_the_allowed_user_and_may_leave_the_user_out()
    {
        BodyRules.ExecCreate(Mutated(Exec(), body => body["User"] = "user"), settings).Should().BeNull();
        BodyRules.ExecCreate(Exec(), settings).Should().BeNull();
    }

    [Fact]
    public void An_exec_with_an_unknown_key_or_no_command_is_refused()
    {
        BodyRules.ExecCreate(Mutated(Exec(), body => body["Entrypoint"] = "x"), settings).Should().NotBeNull();
        BodyRules.ExecCreate(Mutated(Exec(), body => body.Remove("Cmd")), settings).Should().NotBeNull();
        BodyRules.ExecCreate(Mutated(Exec(), body => body["privileged"] = true), settings).Should().NotBeNull();
    }

    public static TheoryData<string, Action<JsonObject>> NetworkMutations() =>
        new()
        {
            { "not internal", body => body["Internal"] = false },
            { "internal left out", body => body.Remove("Internal") },
            { "host driver", body => body["Driver"] = "host" },
            { "overlay driver", body => body["Driver"] = "overlay" },
            { "options", body => body["Options"] = new JsonObject { ["com.docker.network.bridge.name"] = "docker0" } },
            { "attachable", body => body["Attachable"] = true },
            { "a name that is not ours", body => body["Name"] = "bridge" },
            { "a wide block", body => body["IPAM"]!["Config"]![0]!["Subnet"] = "10.0.0.0/8" },
            { "an ipv6 block", body => body["IPAM"]!["Config"]![0]!["Subnet"] = "fd00::/64" },
            { "a gateway", body => body["IPAM"]!["Config"]![0]!["Gateway"] = "10.213.0.1" },
            { "two blocks", body => body["IPAM"]!["Config"]!.AsArray().Add(new JsonObject { ["Subnet"] = "10.213.0.8/29" }) },
            { "ipv6 enabled", body => body["EnableIPv6"] = true },
            { "an unlabelled network", body => body.Remove("Labels") },
        };

    [Theory]
    [MemberData(nameof(NetworkMutations))]
    public void A_network_that_differs_in_one_way_is_refused(string why, Action<JsonObject> change)
    {
        var good = EngineClient.Serialize(new CreateNetworkRequest(
            networkName,
            "bridge",
            Internal: true,
            new Dictionary<string, string> { ["drover.managed"] = "true" },
            new NetworkIpam([new IpamBlock("10.213.4.8/29")])));

        BodyRules.NetworkCreate(Mutated(good, change)).Should().NotBeNull(why);
    }

    [Fact]
    public void Connecting_a_container_to_a_sandbox_network_takes_one_alias_and_nothing_else()
    {
        var good = EngineClient.Serialize(new ConnectNetworkRequest(new string('a', 64), new EndpointSettings([ContainerProfile.EgressAlias])));

        BodyRules.NetworkConnect(Mutated(good, body => body["EndpointConfig"]!["Aliases"] = new JsonArray("kubernetes")), settings).Should().NotBeNull();
        BodyRules.NetworkConnect(Mutated(good, body => body["EndpointConfig"]!["Links"] = new JsonArray("x")), settings).Should().NotBeNull();
        BodyRules.NetworkConnect(Mutated(good, body => body["EndpointConfig"]!["IPAddress"] = "10.0.0.1"), settings).Should().NotBeNull();
        BodyRules.NetworkConnect(Mutated(good, body => body["Container"] = "host-name"), settings).Should().NotBeNull();
        BodyRules.NetworkConnect(Mutated(good, body => body["Container"] = "../x"), settings).Should().NotBeNull();
        BodyRules.NetworkConnect(Mutated(good, body => body.Remove("EndpointConfig")), settings).Should().NotBeNull();
    }

    [Fact]
    public void A_volume_that_is_not_a_sandbox_volume_or_has_a_driver_is_refused()
    {
        var good = Volume();

        BodyRules.VolumeCreate(Mutated(good, body => body["Name"] = "data")).Should().NotBeNull();
        BodyRules.VolumeCreate(Mutated(good, body => body["Driver"] = "local")).Should().NotBeNull();
        BodyRules.VolumeCreate(Mutated(good, body => body["DriverOpts"] = new JsonObject { ["device"] = "/", ["o"] = "bind", ["type"] = "none" })).Should().NotBeNull();
    }

    [Fact]
    public void A_volume_that_keeps_how_its_container_is_made_passes_and_holds_no_proxy_credential()
    {
        var volume = Volume();
        var labels = JsonNode.Parse(volume)!["Labels"]!.AsObject();

        BodyRules.VolumeCreate(volume).Should().BeNull();
        labels.Select(label => label.Key).Should().Contain(["drover.image", "drover.memory", "drover.nanocpus", "drover.shm", "drover.environment"]);
        labels.ToJsonString().Should().NotContain("PROXY", "the proxy credential is never kept in a label");
    }

    [Fact]
    public void A_container_made_again_around_a_kept_volume_passes()
    {
        var labels = JsonNode.Parse(Volume())!["Labels"]!.AsObject().ToDictionary(label => label.Key, label => label.Value!.GetValue<string>());
        var remade = EngineClient.Serialize(ContainerProfile.Remake(labels, Options(), name, "hash"));

        BodyRules.ContainerCreate(remade, name, new GateSettings { Images = [DockerRig.Image, DockerRig.DesktopImage] }).Should().BeNull();
    }

    #endregion

    #region Private Methods

    /// <summary>The home volume of a desktop sandbox with a network, which carries every label the adapter keeps.</summary>
    private static byte[] Volume()
    {
        var spec = DockerRig.Spec() with
        {
            Desktop = true,
            Environment = new Dictionary<string, string> { ["DISPLAY"] = ":0" },
            Network = new NetworkPolicy(NetworkAccess.Open, []),
            EgressToken = "token",
        };

        return EngineClient.Serialize(ContainerProfile.BuildVolume(spec, name, ContainerProfile.Build(spec, Options(), name, "hash")));
    }

    private static DockerOptions Options() =>
        new() { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, DesktopImage = DockerRig.DesktopImage, EgressPort = 8081 };

    private static byte[] Create(NetworkAccess access)
    {
        var spec = DockerRig.Spec() with
        {
            Network = new NetworkPolicy(access, []),
            EgressToken = access is NetworkAccess.Off ? null : "token",
        };
        var options = new DockerOptions { Endpoint = DockerRig.Endpoint, Image = DockerRig.Image, EgressPort = 8081 };

        return EngineClient.Serialize(ContainerProfile.Build(spec, options, name, "hash"));
    }

    private static byte[] Exec() =>
        EngineClient.Serialize(new ExecCreateRequest(true, true, true, false, "/home/user/work", ["A=b"], ["bash", "-c", "ls"]));

    private static byte[] Mutated(byte[] body, Action<JsonObject> change)
    {
        var node = JsonNode.Parse(body)!.AsObject();
        change(node);

        return Encoding.UTF8.GetBytes(node.ToJsonString());
    }

    private static JsonObject Host(JsonObject body) => body["HostConfig"]!.AsObject();

    private static JsonObject Mount(JsonObject body) => Host(body)["Mounts"]![0]!.AsObject();

    #endregion
}
