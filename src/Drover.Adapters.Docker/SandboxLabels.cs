namespace Drover.Adapters.Docker;

/// <summary>The labels every sandbox container and volume carries. The space and group keys are <see cref="SandboxMetadata"/>.</summary>
internal static class SandboxLabels
{
    #region Constants

    public const string Key = "drover.key";

    /// <summary>The SHA-256 of the access token, in hex. The token itself is never stored.</summary>
    public const string Token = "drover.token";

    public const string Managed = "drover.managed";

    #endregion
}
