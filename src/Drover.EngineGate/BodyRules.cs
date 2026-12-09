namespace Drover.EngineGate;

/// <summary>
/// The allow-list for the request bodies the gate reads. Each check returns null when the body is one DroverHand's
/// Docker adapter could have sent, and otherwise a short code for the log (a field name, never a value). Anything not
/// named here is refused: an unknown key, a key in another letter case (the engine reads keys without regard to case),
/// a value of the wrong type, a duplicate key, text that is not JSON, or JSON nested deeper than the shapes below.
/// </summary>
internal static partial class BodyRules
{
    #region Private Fields

    private static readonly JsonDocumentOptions strict = new()
    {
        AllowDuplicateProperties = false,
        AllowTrailingCommas = false,
        CommentHandling = JsonCommentHandling.Disallow,
        MaxDepth = 8,
    };

    private static readonly string[] noSuid = ["suid", "dev", "exec"];

    // /tmp may run programs, as the home folder can; it still never honors setuid or device files.
    private static readonly string[] noSuidInTmp = ["suid", "dev"];

    #endregion

    #region Public Methods

    /// <summary>POST /containers/create?name={name}.</summary>
    public static string? ContainerCreate(byte[] body, string name, GateSettings settings)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            return Keys(root, "body", "Image", "User", "Cmd", "Env", "Labels", "HostConfig")
                ?? Text(root, "Image", settings.Images)
                ?? Text(root, "User", settings.Users)
                ?? Strings(root, "Cmd", required: true, 32, 4096)
                ?? Strings(root, "Env", required: true, 256, 8192)
                ?? Labels(root, "Labels", required: true)
                ?? HostConfig(root, name, settings);
        }
    }

    /// <summary>POST /containers/{name}/exec. The user is the container's own unless one of the allowed users is named.</summary>
    public static string? ExecCreate(byte[] body, GateSettings settings)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            return Keys(root, "body", "AttachStdin", "AttachStdout", "AttachStderr", "Tty", "WorkingDir", "Env", "Cmd", "User", "Privileged")
                ?? Flag(root, "AttachStdin", required: false, null)
                ?? Flag(root, "AttachStdout", required: false, null)
                ?? Flag(root, "AttachStderr", required: false, null)
                ?? Flag(root, "Tty", required: false, null)
                ?? Flag(root, "Privileged", required: false, false)
                ?? (root.TryGetProperty("User", out _) ? Text(root, "User", settings.Users) : null)
                ?? (root.TryGetProperty("WorkingDir", out var folder) && (folder.ValueKind != JsonValueKind.String || folder.GetString()!.Length > 4096) ? "WorkingDir" : null)
                ?? Strings(root, "Env", required: false, 256, 8192)
                ?? Strings(root, "Cmd", required: true, 256, 65536);
        }
    }

    /// <summary>POST /volumes/create.</summary>
    public static string? VolumeCreate(byte[] body)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            return Keys(root, "body", "Name", "Labels")
                ?? Named(root, "Name", ContainerName())
                ?? Labels(root, "Labels", required: false);
        }
    }

    /// <summary>POST /networks/create. Only an internal bridge network of the adapter's own name, with one /29 block.</summary>
    public static string? NetworkCreate(byte[] body)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            return Keys(root, "body", "Name", "Driver", "Internal", "Labels", "IPAM")
                ?? Named(root, "Name", NetworkName())
                ?? Text(root, "Driver", ["bridge"])
                ?? Flag(root, "Internal", required: true, true)
                ?? Labels(root, "Labels", required: true)
                ?? Ipam(root);
        }
    }

    /// <summary>POST /networks/{name}/connect. Only a container by its id or its sandbox name, under the one alias.</summary>
    public static string? NetworkConnect(byte[] body, GateSettings settings)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            var refused = Keys(root, "body", "Container", "EndpointConfig") ?? Named(root, "Container", AnyContainer());

            if (refused is not null)
            {
                return refused;
            }

            if (!root.TryGetProperty("EndpointConfig", out var endpoint))
            {
                return "EndpointConfig";
            }

            if (Keys(endpoint, "EndpointConfig", "Aliases") is { } wrong)
            {
                return wrong;
            }

            return Strings(endpoint, "Aliases", required: true, 1, 64) is { } aliases
                ? aliases
                : endpoint.GetProperty("Aliases")[0].GetString() == settings.EgressAlias ? null : "Aliases";
        }
    }

    /// <summary>POST /networks/{name}/disconnect.</summary>
    public static string? NetworkDisconnect(byte[] body)
    {
        if (Parse(body) is not { } document)
        {
            return "not_json";
        }

        using (document)
        {
            var root = document.RootElement;

            return Keys(root, "body", "Container", "Force")
                ?? Named(root, "Container", AnyContainer())
                ?? Flag(root, "Force", required: false, null);
        }
    }

    public static bool IsContainerName(string text) => ContainerName().IsMatch(text);

    #endregion

    #region Container Rules

    private static string? HostConfig(JsonElement root, string name, GateSettings settings)
    {
        if (!root.TryGetProperty("HostConfig", out var host))
        {
            return "HostConfig";
        }

        return Keys(
                host,
                "HostConfig",
                "Memory",
                "MemorySwap",
                "NanoCpus",
                "PidsLimit",
                "CapDrop",
                "SecurityOpt",
                "ReadonlyRootfs",
                "NetworkMode",
                "Init",
                "Privileged",
                "Runtime",
                "Tmpfs",
                "Mounts",
                "RestartPolicy",
                "ShmSize")
            ?? Limit(host, "Memory", settings.MaxMemoryBytes)
            ?? Limit(host, "MemorySwap", settings.MaxMemoryBytes)
            ?? (host.GetProperty("MemorySwap").GetInt64() == host.GetProperty("Memory").GetInt64() ? null : "MemorySwap")
            ?? Limit(host, "NanoCpus", settings.MaxNanoCpus)
            ?? Limit(host, "PidsLimit", settings.MaxPids)
            ?? (host.TryGetProperty("ShmSize", out _) ? Limit(host, "ShmSize", settings.MaxMemoryBytes) : null)
            ?? Exactly(host, "CapDrop", "ALL")
            ?? Exactly(host, "SecurityOpt", "no-new-privileges")
            ?? Flag(host, "ReadonlyRootfs", required: true, true)
            ?? Flag(host, "Init", required: false, null)
            ?? Flag(host, "Privileged", required: false, false)
            ?? NetworkMode(host, name)
            ?? Runtime(host, settings)
            ?? Tmpfs(host)
            ?? Mounts(host, name, settings)
            ?? Restart(host);
    }

    private static string? NetworkMode(JsonElement host, string name)
    {
        if (!host.TryGetProperty("NetworkMode", out var mode) || mode.ValueKind != JsonValueKind.String)
        {
            return "NetworkMode";
        }

        // Closed, or the sandbox's own network and no other: never host, bridge, a container's or another sandbox's.
        return mode.GetString() == "none" || mode.GetString() == $"drover-net-{name["drover-".Length..]}" ? null : "NetworkMode";
    }

    private static string? Runtime(JsonElement host, GateSettings settings) =>
        !host.TryGetProperty("Runtime", out var runtime)
            ? null
            : runtime.ValueKind == JsonValueKind.String && settings.Runtime is not null && runtime.GetString() == settings.Runtime ? null : "Runtime";

    private static string? Tmpfs(JsonElement host)
    {
        if (!host.TryGetProperty("Tmpfs", out var folders))
        {
            return null;
        }

        if (Keys(folders, "Tmpfs", "/tmp", "/run") is { } unknown)
        {
            return unknown;
        }

        foreach (var folder in folders.EnumerateObject())
        {
            var text = folder.Value.ValueKind == JsonValueKind.String ? folder.Value.GetString()! : string.Empty;
            var options = text.Split(',');

            if (!TmpfsOptions().IsMatch(text) || !options.Contains("nosuid") || !options.Contains("nodev") || options.Intersect(folder.Name == "/tmp" ? noSuidInTmp : noSuid).Any())
            {
                return "Tmpfs";
            }
        }

        return null;
    }

    private static string? Mounts(JsonElement host, string name, GateSettings settings)
    {
        if (!host.TryGetProperty("Mounts", out var mounts) || mounts.ValueKind != JsonValueKind.Array || mounts.GetArrayLength() != 1)
        {
            return "Mounts";
        }

        var mount = mounts[0];

        return Keys(mount, "Mounts", "Type", "Source", "Target")
            ?? Text(mount, "Type", ["volume"])
            ?? Text(mount, "Source", [name])
            ?? Text(mount, "Target", [settings.MountTarget]);
    }

    private static string? Restart(JsonElement host) =>
        host.TryGetProperty("RestartPolicy", out var policy) ? Keys(policy, "RestartPolicy", "Name") ?? Text(policy, "Name", ["no"]) : "RestartPolicy";

    #endregion

    #region Network Rules

    private static string? Ipam(JsonElement root)
    {
        if (!root.TryGetProperty("IPAM", out var ipam))
        {
            return "IPAM";
        }

        if (Keys(ipam, "IPAM", "Config") is { } wrong)
        {
            return wrong;
        }

        if (!ipam.TryGetProperty("Config", out var config) || config.ValueKind != JsonValueKind.Array || config.GetArrayLength() != 1)
        {
            return "IPAM";
        }

        return Keys(config[0], "IPAM", "Subnet") ?? Named(config[0], "Subnet", SmallBlock());
    }

    #endregion

    #region Shapes

    private static JsonDocument? Parse(byte[] body)
    {
        try
        {
            return JsonDocument.Parse(body, strict);
        }
#pragma warning disable DRV0005
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    /// <summary>The element is an object and every key it has is one of <paramref name="allowed"/>, spelled exactly so.</summary>
    private static string? Keys(JsonElement element, string where, params string[] allowed)
    {
        if (element.ValueKind != JsonValueKind.Object)
        {
            return where;
        }

        var unknown = element.EnumerateObject().FirstOrDefault(property => !allowed.Contains(property.Name, StringComparer.Ordinal));

        // The key's name is the client's text. It reaches the log only when it is a plain word.
        return unknown.Value.ValueKind == JsonValueKind.Undefined
            ? null
            : $"{where}.{(PlainWord().IsMatch(unknown.Name) ? unknown.Name : "key")}";
    }

    private static string? Text(JsonElement element, string name, IReadOnlyList<string> allowed) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String && allowed.Contains(value.GetString()!, StringComparer.Ordinal)
            ? null
            : name;

    private static string? Named(JsonElement element, string name, Regex shape) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String && shape.IsMatch(value.GetString()!) ? null : name;

    /// <summary>A boolean that is there, or may be left out. <paramref name="must"/> is the only value it may have, or null for either.</summary>
    private static string? Flag(JsonElement element, string name, bool required, bool? must)
    {
        if (!element.TryGetProperty(name, out var value))
        {
            return required ? name : null;
        }

        return value.ValueKind is JsonValueKind.True or JsonValueKind.False && (must is null || value.GetBoolean() == must) ? null : name;
    }

    private static string? Limit(JsonElement element, string name, long ceiling) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out var number) && number > 0 && number <= ceiling
            ? null
            : name;

    private static string? Strings(JsonElement element, string name, bool required, int most, int longest)
    {
        if (!element.TryGetProperty(name, out var list))
        {
            return required ? name : null;
        }

        return list.ValueKind == JsonValueKind.Array
            && list.GetArrayLength() <= most
            && list.EnumerateArray().All(item => item.ValueKind == JsonValueKind.String && item.GetString()!.Length <= longest)
                ? null
                : name;
    }

    private static string? Exactly(JsonElement element, string name, string only) =>
        element.TryGetProperty(name, out var list)
        && list.ValueKind == JsonValueKind.Array
        && list.GetArrayLength() == 1
        && list[0].ValueKind == JsonValueKind.String
        && list[0].GetString() == only
            ? null
            : name;

    /// <summary>An object of text values whose names all begin <c>drover.</c>, so a label never stands in for one the engine reads.</summary>
    private static string? Labels(JsonElement element, string name, bool required)
    {
        if (!element.TryGetProperty(name, out var labels))
        {
            return required ? name : null;
        }

        return labels.ValueKind == JsonValueKind.Object
            && labels.EnumerateObject().Count() <= 32
            && labels.EnumerateObject().All(label => label.Name.StartsWith("drover.", StringComparison.Ordinal)
                && label.Name.Length <= 128
                && label.Value.ValueKind == JsonValueKind.String
                && label.Value.GetString()!.Length <= 1024)
                ? null
                : name;
    }

    [GeneratedRegex("^[A-Za-z]{1,32}$", RegexOptions.CultureInvariant)]
    private static partial Regex PlainWord();

    [GeneratedRegex("^drover-[0-9a-f]{32}$", RegexOptions.CultureInvariant)]
    private static partial Regex ContainerName();

    [GeneratedRegex("^drover-net-[0-9a-f]{32}$", RegexOptions.CultureInvariant)]
    private static partial Regex NetworkName();

    [GeneratedRegex("^([0-9a-f]{64}|drover-[0-9a-f]{32})$", RegexOptions.CultureInvariant)]
    private static partial Regex AnyContainer();

    [GeneratedRegex(@"^(\d{1,3}\.){3}\d{1,3}/29$", RegexOptions.CultureInvariant)]
    private static partial Regex SmallBlock();

    [GeneratedRegex("^[a-z0-9=,]+$", RegexOptions.CultureInvariant)]
    private static partial Regex TmpfsOptions();

    #endregion
}
