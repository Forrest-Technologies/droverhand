namespace Drover.Domain.Connectors;

/// <summary>
/// One job queued for a person's computer while a tool call waits for it. Lives only while the call runs; deleted on
/// result, timeout, lease loss, or cancel.
/// </summary>
public sealed class ConnectorJob : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    public Guid ConnectorId { get; set; }

    /// <summary>The tool call waiting on this job. Plain column: <c>tool_calls</c> may carry the everyone audience.</summary>
    public Guid ToolCallId { get; set; }

    public ConnectorJobKind Kind { get; set; }

    public JsonElement Request { get; set; }

    public ConnectorJobStatus Status { get; set; } = ConnectorJobStatus.Queued;

    public Guid? ClaimId { get; set; }

    public bool Unattended { get; set; }

    public bool Shared { get; set; }

    public DateTimeOffset? LeaseExpiresAt { get; set; }

    public JsonElement? Result { get; set; }

    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;

    #endregion
}
