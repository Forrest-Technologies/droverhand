namespace Drover.Adapters.Docker;

// The request and response shapes Drover uses, from the Docker Engine API (https://docs.docker.com/reference/api/engine/).
// Docker names its fields in PascalCase and the options below keep them as written. They never leave this project.

/// <summary>POST /containers/create.</summary>
internal sealed record CreateContainerRequest(
    string Image,
    string User,
    IReadOnlyList<string> Cmd,
    IReadOnlyList<string> Env,
    IReadOnlyDictionary<string, string> Labels,
    HostConfig HostConfig);

internal sealed record HostConfig(
    long Memory,
    long MemorySwap,
    long NanoCpus,
    long PidsLimit,
    IReadOnlyList<string> CapDrop,
    IReadOnlyList<string> SecurityOpt,
    bool ReadonlyRootfs,
    string NetworkMode,
    bool Init,
    bool Privileged,
    string? Runtime,
    IReadOnlyDictionary<string, string> Tmpfs,
    IReadOnlyList<MountRequest> Mounts,
    RestartPolicy RestartPolicy,
    long? ShmSize = null);

internal sealed record MountRequest(string Type, string Source, string Target);

/// <summary>POST /volumes/create. The volume is made first, with its labels, and the container only mounts it by name.</summary>
internal sealed record CreateVolumeRequest(string Name, IReadOnlyDictionary<string, string> Labels);

internal sealed record RestartPolicy(string Name);

internal sealed record CreateContainerReply(string Id);

/// <summary>GET /containers/{name}/json.</summary>
internal sealed record ContainerReply(string Id, string? Name, ContainerState? State, ContainerConfig? Config, InspectedHostConfig? HostConfig = null, string? Image = null);

internal sealed record ImageReply(string Id);

internal sealed record ContainerState(string? Status, bool Running);

internal sealed record ContainerConfig(IReadOnlyDictionary<string, string>? Labels, IReadOnlyList<string>? Env = null, string? Image = null);

internal sealed record InspectedHostConfig(
    string? NetworkMode,
    long? Memory = null,
    long? NanoCpus = null,
    long? ShmSize = null,
    IReadOnlyDictionary<string, string>? Tmpfs = null);

/// <summary>POST /networks/create. Always internal: a network with no route to the host or the outside.</summary>
internal sealed record CreateNetworkRequest(
    string Name,
    string Driver,
    bool Internal,
    IReadOnlyDictionary<string, string> Labels,
    NetworkIpam IPAM);

internal sealed record NetworkIpam(IReadOnlyList<IpamBlock> Config);

internal sealed record IpamBlock(string Subnet);

internal sealed record CreateNetworkReply(string Id);

/// <summary>GET /networks/{name}, and one row of GET /networks.</summary>
internal sealed record NetworkReply(
    string Id,
    string Name,
    IReadOnlyDictionary<string, string>? Labels,
    IReadOnlyDictionary<string, NetworkMember>? Containers,
    NetworkIpamReply? IPAM = null);

internal sealed record NetworkMember(string? Name);

internal sealed record NetworkIpamReply(IReadOnlyList<IpamBlockReply>? Config);

internal sealed record IpamBlockReply(string? Subnet);

/// <summary>POST /networks/{name}/connect.</summary>
internal sealed record ConnectNetworkRequest(string Container, EndpointSettings EndpointConfig);

internal sealed record EndpointSettings(IReadOnlyList<string> Aliases);

/// <summary>POST /networks/{name}/disconnect.</summary>
internal sealed record DisconnectNetworkRequest(string Container, bool Force);

/// <summary>One row of GET /containers/json.</summary>
internal sealed record ContainerSummary(string Id, IReadOnlyList<string>? Names, IReadOnlyDictionary<string, string>? Labels);

/// <summary>GET /volumes/{name}.</summary>
internal sealed record VolumeReply(string Name, IReadOnlyDictionary<string, string>? Labels);

/// <summary>POST /containers/{name}/exec.</summary>
internal sealed record ExecCreateRequest(
    bool AttachStdin,
    bool AttachStdout,
    bool AttachStderr,
    bool Tty,
    string? WorkingDir,
    IReadOnlyList<string> Env,
    IReadOnlyList<string> Cmd);

internal sealed record ExecCreateReply(string Id);

/// <summary>POST /exec/{id}/start.</summary>
internal sealed record ExecStartRequest(bool Detach, bool Tty);

/// <summary>GET /exec/{id}/json.</summary>
internal sealed record ExecReply(bool Running, int? ExitCode, int Pid);

/// <summary>The error body of every failed call.</summary>
internal sealed record EngineMessage(string? Message);
