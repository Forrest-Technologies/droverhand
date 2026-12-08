namespace Drover.Domain.Connectors;

/// <summary>
/// A person's once-per-conversation approval letting a root bot (and runs in its tree) work on one computer.
/// Keyed by <c>(space_id, connector_id, thread_id, bot_id)</c>.
/// </summary>
public sealed class ConnectorThreadApproval : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    public Guid ConnectorId { get; set; }

    /// <summary>The root run's thread. Plain column: a shared thread carries the everyone audience.</summary>
    public Guid ThreadId { get; set; }

    /// <summary>The root run's bot. Plain column.</summary>
    public Guid BotId { get; set; }

    public Guid ApprovedBy { get; set; }

    public DateTimeOffset ApprovedAt { get; set; } = DateTimeOffset.UtcNow;

    public bool ApprovedShared { get; set; }

    #endregion
}
