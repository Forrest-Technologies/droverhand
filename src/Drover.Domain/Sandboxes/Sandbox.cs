namespace Drover.Domain.Sandboxes;

/// <summary>A sandbox owned by one bot. Access by other bots follows the sandbox policy.</summary>
public sealed class Sandbox : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid OwnerBotId { get; set; }

    public SandboxPolicy Policy { get; set; } = SandboxPolicy.Private;

    public required string Provider { get; set; }

    public required string ProviderSandboxId { get; set; }

    public SandboxState State { get; set; } = SandboxState.Creating;

    /// <summary>The per-sandbox token in the vault. A plain column: secrets have an audience and this row has none.</summary>
    public Guid? AccessSecretId { get; set; }

    public DateTimeOffset? LastUsedAt { get; set; }

    public DateTimeOffset? ExpiresAt { get; set; }

    public DateTimeOffset? RetireAfter { get; set; }

    /// <summary>
    /// When a person paused the sandbox, or null. While set, no bot's work uses the sandbox, so a pause holds until a
    /// person uses the sandbox again (starts it, runs a command, sends input, or wakes its screen), which clears it.
    /// </summary>
    public DateTimeOffset? PausedByPersonAt { get; set; }

    /// <summary>
    /// The network rules the provider is known to have in force, as last recorded by the broker, or null when they
    /// are unknown and must be set again before the sandbox is used. Null before any use and after any failure to
    /// set them, so the next use applies them again.
    /// </summary>
    public NetworkPolicy? AppliedNetwork { get; set; }

    /// <summary>
    /// Not written and not read. Before an owner decision of 2026-11-20 it made every read from the sandbox taint the
    /// run, and a clean run's command ask. The column stays so the schema needs no migration; dropping it is a
    /// migration, which is for the owner to decide.
    /// </summary>
    public bool Tainted { get; set; }

    #endregion
}
