namespace Drover.Adapters.Docker;

/// <summary>The labels every sandbox container and volume carries. The space and group keys are <see cref="SandboxMetadata"/>.</summary>
internal static class SandboxLabels
{
    #region Constants

    public const string Key = "drover.key";

    /// <summary>The SHA-256 of the access token, in hex. The token itself is never stored.</summary>
    public const string Token = "drover.token";

    public const string Managed = "drover.managed";

    // What the home volume keeps of how its container was made, so a container removed by something other than the
    // adapter (a host-wide prune of stopped containers) can be made again around it. None of it is a secret: the
    // proxy credential is never kept and comes back when the broker sets the network again.

    public const string Image = "drover.image";

    public const string Memory = "drover.memory";

    public const string NanoCpus = "drover.nanocpus";

    public const string ShmSize = "drover.shm";

    /// <summary>The environment the sandbox was made with beyond its home folder, as a JSON array of NAME=value entries.</summary>
    public const string Environment = "drover.environment";

    #endregion
}
