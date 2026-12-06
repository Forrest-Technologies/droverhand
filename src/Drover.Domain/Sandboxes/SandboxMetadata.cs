namespace Drover.Domain.Sandboxes;

/// <summary>
/// The metadata keys a provider stores with each sandbox at creation and checks against the handle on every later
/// operation. Every adapter writes and reads these same keys.
/// </summary>
public static class SandboxMetadata
{
    #region Properties

    public const string Space = "drover.space";

    public const string Group = "drover.group";

    #endregion
}
