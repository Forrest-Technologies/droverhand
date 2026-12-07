namespace Drover.Domain.Phone;

/// <summary>
/// One outbound call placed for a bot's run in a space. Its provider-specific id is scoped to that space.
/// </summary>
public sealed class PhoneCall : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    public Guid BotId { get; set; }

    public Guid ThreadId { get; set; }

    public Guid RunId { get; set; }

    public Guid PrincipalUserId { get; set; }

    public required string ProviderKind { get; set; }

    public required string ProviderCallId { get; set; }

    public required string PhoneNumber { get; set; }

    public required string TaskSummary { get; set; }

    public PhoneCallStatus Status { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
