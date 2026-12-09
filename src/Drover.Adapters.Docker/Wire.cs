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
internal sealed record ContainerReply(string Id, string? Name, ContainerState? State, ContainerConfig? Config);

internal sealed record ContainerState(string? Status, bool Running);

internal sealed record ContainerConfig(IReadOnlyDictionary<string, string>? Labels);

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
