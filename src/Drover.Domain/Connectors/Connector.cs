namespace Drover.Domain.Connectors;

/// <summary>
/// A person's own computer paired with one space. Always belongs to one person (<c>audience_user_id</c> is never
/// <see cref="Audience.Everyone"/>) and cascades out when that person's membership in the space is removed.
/// </summary>
public sealed class Connector : ISpaceOwned, IAudienceScoped
{
    #region Constants

    public const string BrowserPlatform = "chromium";

    #endregion

    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    public string Name { get; set; } = string.Empty;

    public string Platform { get; set; } = string.Empty;

    public string? Version { get; set; }

    public List<ConnectorFolder> Folders { get; set; } = [];

    public List<string> Agents { get; set; } = [];

    /// <summary>The screen this computer offers, or null when it offers none. Only the computer itself reports it.</summary>
    public ConnectorScreen? Screen { get; set; }

    public bool AllowRoutines { get; set; }

    public bool AllowShared { get; set; }

    /// <summary>
    /// False (the default): every bot its person talks to may use this computer, as its grants allow. True: only the
    /// bots chosen in <c>connector_bots</c>, so none until one is chosen. Set by its person on the server, never by the
    /// computer.
    /// </summary>
    public bool OnlyChosenBots { get; set; }

    public string? PairingCodeHash { get; set; }

    public DateTimeOffset? PairingExpiresAt { get; set; }

    public DateTimeOffset? PairedAt { get; set; }

    public Guid CredentialStamp { get; set; } = Guid.CreateVersion7();

    public DateTimeOffset? LastSeenAt { get; set; }

    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;

    #endregion
}
