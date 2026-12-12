namespace Drover.Adapters.Tests.Support;

/// <summary>
/// A small in-memory Docker engine for the checks the recorded fixtures cannot make: what the adapter does across
/// several calls (a network made, a container made again, a failure half way). It keeps containers, volumes and
/// networks, answers the calls the adapter makes, and records every request.
/// </summary>
internal sealed class FakeDockerEngine : HttpMessageHandler
{
    #region Private Fields

    private readonly Lock gate = new();

    private readonly Dictionary<string, FakeContainer> containers = [];

    private readonly Dictionary<string, FakeNetwork> networks = [];

    private readonly List<string> volumes = [];

    private readonly List<string> calls = [];

    private readonly List<(string Path, string Body)> bodies = [];

    private int nextId;

    #endregion

    #region Constants

    /// <summary>The id the engine gives the server's own container, which the adapter attaches to each network.</summary>
    public const string ServerId = "server-container-id";

    public const string ServerName = "drover-server";

    #endregion

    #region Properties

    /// <summary>When set, a container whose create carries this network mode fails with a server error, once.</summary>
    public string? FailCreateWithNetworkMode { get; set; }

    /// <summary>When true, making a network fails with a server error.</summary>
    public bool FailNetworkCreate { get; set; }

    /// <summary>True when the engine has no container for the server, as when the server runs outside Docker.</summary>
    public bool ServerAbsent { get; set; }

    /// <summary>When true, looking for the server's container fails with a server error, as an engine that is not up yet.</summary>
    public bool FailServerLookup { get; set; }

    /// <summary>How many upcoming container starts find that a host cleanup removed the stopped container.</summary>
    public int RemoveBeforeStarts { get; set; }

    /// <summary>The id every image name stands for now. Changing it is a rebuilt image.</summary>
    public string ImageId { get; set; } = "image";

    #endregion

    #region Public Methods

    public IReadOnlyList<string> Calls
    {
        get
        {
            lock (gate)
            {
                return [.. calls];
            }
        }
    }

    public IReadOnlyList<(string Path, string Body)> Bodies
    {
        get
        {
            lock (gate)
            {
                return [.. bodies];
            }
        }
    }

    public IReadOnlyDictionary<string, FakeNetwork> Networks
    {
        get
        {
            lock (gate)
            {
                return new Dictionary<string, FakeNetwork>(networks);
            }
        }
    }

    public IReadOnlyDictionary<string, FakeContainer> Containers
    {
        get
        {
            lock (gate)
            {
                return new Dictionary<string, FakeContainer>(containers);
            }
        }
    }

    public IReadOnlyDictionary<string, IReadOnlyDictionary<string, string>> Volumes
    {
        get
        {
            lock (gate)
            {
                return volumes.ToDictionary(name => name, name => (IReadOnlyDictionary<string, string>)VolumeLabels(name));
            }
        }
    }

    /// <summary>What <c>docker container prune</c> does: removes every container that is not running, and nothing else.</summary>
    public void Prune()
    {
        lock (gate)
        {
            foreach (var stopped in containers.Values.Where(container => !container.Running).ToList())
            {
                _ = RemoveContainer(stopped.Name);
            }
        }
    }

    /// <summary>Removes a container behind the adapter's back, whatever its state.</summary>
    public void Remove(string name)
    {
        lock (gate)
        {
            _ = RemoveContainer(name);
        }
    }

    /// <summary>Adds a network the adapter did not make this run, as one left by a server that stopped.</summary>
    public void AddNetwork(string name, string subnet, params string[] members)
    {
        lock (gate)
        {
            networks[name] = new FakeNetwork(name, subnet, [.. members]);
        }
    }

    #endregion

    #region Overrides

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var body = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellationToken);
        var path = request.RequestUri!.AbsolutePath;
        var query = request.RequestUri.Query;

        lock (gate)
        {
            calls.Add($"{request.Method.Method} {path}");
            bodies.Add(($"{request.Method.Method} {path}", body));

            return Answer(request.Method.Method, path, query, body);
        }
    }

    #endregion

    #region Private Methods

    private HttpResponseMessage Answer(string method, string path, string query, string body)
    {
        var parts = path.Trim('/').Split('/').Select(Uri.UnescapeDataString).ToArray();

        return (method, parts) switch
        {
            ("GET", ["_ping"]) => Status(200),
            ("GET", ["images", _, "json"]) => Json(200, JsonSerializer.Serialize(new { Id = ImageId })),
            ("POST", ["volumes", "create"]) => CreateVolume(body),
            ("GET", ["volumes", var name]) => volumes.Contains(name) ? Json(200, JsonSerializer.Serialize(new { Name = name, Labels = VolumeLabels(name) })) : Status(404),
            ("DELETE", ["volumes", var name]) => volumes.Remove(name) ? Status(204) : Status(404),
            ("GET", ["containers", "json"]) => ListContainers(query),
            ("POST", ["containers", "create"]) => CreateContainer(query, body),
            ("GET", ["containers", var name, "json"]) => InspectContainer(name),
            ("POST", ["containers", var name, "start"]) => StartContainer(name),
            ("POST", ["containers", var name, "stop"]) => Change(name, container => container.Running = false),
            ("POST", ["containers", var name, "rename"]) => Rename(name, query),
            ("DELETE", ["containers", var name]) => RemoveContainer(name),
            ("GET", ["networks"]) => Json(200, JsonSerializer.Serialize(networks.Values.Select(Describe))),
            ("POST", ["networks", "create"]) => CreateNetwork(body),
            ("GET", ["networks", var name]) => networks.TryGetValue(name, out var network) ? Json(200, JsonSerializer.Serialize(Describe(network))) : Status(404),
            ("POST", ["networks", var name, "connect"]) => Connect(name, body),
            ("POST", ["networks", var name, "disconnect"]) => Disconnect(name, body),
            ("DELETE", ["networks", var name]) => networks.Remove(name) ? Status(204) : Status(404),
            _ => Json(500, """{"message":"The fake engine does not know this call."}"""),
        };
    }

    private Dictionary<string, string> VolumeLabels(string name) => labelsOfVolume.GetValueOrDefault(name) ?? [];

    private readonly Dictionary<string, Dictionary<string, string>> labelsOfVolume = [];

    private HttpResponseMessage CreateVolume(string body)
    {
        using var document = JsonDocument.Parse(body);
        var name = document.RootElement.GetProperty("Name").GetString()!;
        if (volumes.Contains(name))
        {
            // The engine answers a volume that is already there with that volume, its labels unchanged.
            return Json(201, JsonSerializer.Serialize(new { Name = name }));
        }

        volumes.Add(name);
        labelsOfVolume[name] = document.RootElement.GetProperty("Labels").EnumerateObject().ToDictionary(label => label.Name, label => label.Value.GetString()!);

        return Json(201, JsonSerializer.Serialize(new { Name = name }));
    }

    private HttpResponseMessage CreateContainer(string query, string body)
    {
        var name = Uri.UnescapeDataString(query.Split("name=")[1]);
        using var document = JsonDocument.Parse(body);
        var host = document.RootElement.GetProperty("HostConfig");
        var mode = host.GetProperty("NetworkMode").GetString()!;

        if (containers.ContainsKey(name))
        {
            return Json(409, """{"message":"Conflict. The container name is already in use."}""");
        }

        if (FailCreateWithNetworkMode is not null && mode == FailCreateWithNetworkMode)
        {
            FailCreateWithNetworkMode = null;

            return Json(500, """{"message":"engine trouble"}""");
        }

        var config = document.RootElement;
        containers[name] = new FakeContainer(
            name,
            $"container-{++nextId}",
            config.GetProperty("Image").GetString()!,
            ImageId,
            [.. config.GetProperty("Env").EnumerateArray().Select(entry => entry.GetString()!)],
            config.GetProperty("Labels").EnumerateObject().ToDictionary(label => label.Name, label => label.Value.GetString()!),
            mode)
        {
            Tmpfs = host.TryGetProperty("Tmpfs", out var tmpfs) ? tmpfs.EnumerateObject().ToDictionary(entry => entry.Name, entry => entry.Value.GetString()!) : [],
            Memory = host.GetProperty("Memory").GetInt64(),
            NanoCpus = host.GetProperty("NanoCpus").GetInt64(),
            ShmSize = host.TryGetProperty("ShmSize", out var shm) && shm.ValueKind == JsonValueKind.Number ? shm.GetInt64() : null,
        };

        if (networks.TryGetValue(mode, out var joined))
        {
            joined.Members.Add(containers[name].Id);
        }

        return Json(201, JsonSerializer.Serialize(new { Id = containers[name].Id }));
    }

    private HttpResponseMessage InspectContainer(string name)
    {
        if (name == ServerName || name == ServerId)
        {
            // The engine proxy describes no container but a sandbox, so the server cannot read its own this way.
            return Status(403);
        }

        if (!containers.TryGetValue(name, out var container))
        {
            return Status(404);
        }

        return Json(
            200,
            JsonSerializer.Serialize(new
            {
                Id = container.Id,
                Name = $"/{container.Name}",
                State = new { Status = container.Running ? "running" : "exited", Running = container.Running },
                Config = new { container.Labels, container.Env, container.Image },
                HostConfig = new { container.NetworkMode, container.Tmpfs, container.Memory, container.NanoCpus, container.ShmSize },
                Image = container.ImageId,
            }));
    }

    private HttpResponseMessage ListContainers(string query)
    {
        var filter = Uri.UnescapeDataString(query);

        if (filter.Contains("\"id\"", StringComparison.Ordinal) || filter.Contains("\"name\"", StringComparison.Ordinal))
        {
            if (FailServerLookup)
            {
                return Json(500, """{"message":"engine trouble"}""");
            }

            var server = !ServerAbsent && (filter.Contains($"\"{ServerId[..6]}", StringComparison.Ordinal) || filter.Contains($"^/{ServerName}$", StringComparison.Ordinal));

            return Json(200, server ? JsonSerializer.Serialize(new[] { new { Id = ServerId, Names = new[] { $"/{ServerName}" }, Labels = new Dictionary<string, string>() } }) : "[]");
        }

        var matching = containers.Values.Where(container => container.Labels.Any(label => filter.Contains($"{label.Key}={label.Value}", StringComparison.Ordinal) && label.Key == "drover.key"));

        return Json(200, JsonSerializer.Serialize(matching.Select(container => new { container.Id, Names = new[] { $"/{container.Name}" }, container.Labels })));
    }

    private HttpResponseMessage Change(string name, Action<FakeContainer> change)
    {
        if (!containers.TryGetValue(name, out var container))
        {
            return Status(404);
        }

        change(container);

        return Status(204);
    }

    private HttpResponseMessage StartContainer(string name)
    {
        if (RemoveBeforeStarts > 0)
        {
            RemoveBeforeStarts--;
            _ = RemoveContainer(name);
            return Status(404);
        }

        return Change(name, container => container.Running = true);
    }

    private HttpResponseMessage Rename(string name, string query)
    {
        if (!containers.Remove(name, out var container))
        {
            return Status(404);
        }

        var newName = Uri.UnescapeDataString(query.Split("name=")[1]);
        containers[newName] = container with { Name = newName };

        return Status(204);
    }

    private HttpResponseMessage RemoveContainer(string name)
    {
        if (!containers.Remove(name, out var container))
        {
            return Status(404);
        }

        foreach (var network in networks.Values)
        {
            network.Members.Remove(container.Id);
        }

        return Status(204);
    }

    private HttpResponseMessage CreateNetwork(string body)
    {
        using var document = JsonDocument.Parse(body);
        var name = document.RootElement.GetProperty("Name").GetString()!;

        if (FailNetworkCreate)
        {
            return Json(500, """{"message":"no address pool left"}""");
        }

        if (networks.ContainsKey(name))
        {
            return Json(409, """{"message":"network already exists"}""");
        }

        var subnet = document.RootElement.GetProperty("IPAM").GetProperty("Config")[0].GetProperty("Subnet").GetString()!;
        networks[name] = new FakeNetwork(name, subnet, []) { Internal = document.RootElement.GetProperty("Internal").GetBoolean() };

        return Json(201, JsonSerializer.Serialize(new { Id = $"network-{name}" }));
    }

    private HttpResponseMessage Connect(string name, string body)
    {
        using var document = JsonDocument.Parse(body);

        if (!networks.TryGetValue(name, out var network))
        {
            return Status(404);
        }

        network.Members.Add(document.RootElement.GetProperty("Container").GetString()!);
        network.Aliases.AddRange(document.RootElement.GetProperty("EndpointConfig").GetProperty("Aliases").EnumerateArray().Select(alias => alias.GetString()!));

        return Status(200);
    }

    private HttpResponseMessage Disconnect(string name, string body)
    {
        using var document = JsonDocument.Parse(body);

        if (!networks.TryGetValue(name, out var network))
        {
            return Status(404);
        }

        network.Members.Remove(document.RootElement.GetProperty("Container").GetString()!);

        return Status(200);
    }

    private static object Describe(FakeNetwork network) =>
        new
        {
            Id = $"network-{network.Name}",
            network.Name,
            Labels = new Dictionary<string, string> { ["drover.managed"] = "true" },
            Containers = network.Members.ToDictionary(member => member, member => new { Name = member }),
            IPAM = new { Config = new[] { new { network.Subnet } } },
        };

    private static HttpResponseMessage Status(int status) => new((HttpStatusCode)status);

    private static HttpResponseMessage Json(int status, string text) =>
        new((HttpStatusCode)status) { Content = new StringContent(text, Encoding.UTF8, "application/json") };

    #endregion
}

internal sealed record FakeContainer(string Name, string Id, string Image, string ImageId, List<string> Env, Dictionary<string, string> Labels, string NetworkMode)
{
    public bool Running { get; set; }

    public Dictionary<string, string> Tmpfs { get; set; } = [];

    public long Memory { get; init; }

    public long NanoCpus { get; init; }

    public long? ShmSize { get; init; }
}

internal sealed class FakeNetwork(string name, string subnet, List<string> members)
{
    #region Properties

    public string Name { get; } = name;

    public string Subnet { get; } = subnet;

    public List<string> Members { get; } = members;

    public List<string> Aliases { get; } = [];

    public bool Internal { get; set; }

    #endregion
}
