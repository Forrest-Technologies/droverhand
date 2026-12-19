namespace Drover.Domain.Push;

/// <summary>
/// One installation of one person that may be woken through Expo. The token is the only address Expo needs. A
/// registration belongs to a person, not to a space, so the row is the person's alone in every space. The token is
/// never returned by the API and never written to a log.
/// </summary>
public sealed class ExpoPushRegistration : IUserOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid UserId { get; set; }

    /// <summary>The installation this token belongs to, chosen by the device and bound to the signed-in person.</summary>
    public Guid InstallationId { get; set; }

    /// <summary>The Expo push token for this installation. Unique: one token wakes one person.</summary>
    public required string Token { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    /// <summary>The ticket Expo returned for the last send, kept until its receipt is read. Never a token.</summary>
    public string? PendingTicketId { get; set; }

    /// <summary>When the pending ticket was stored, so a receipt is asked for only after Expo has had time to write it.</summary>
    public DateTimeOffset? TicketedAt { get; set; }

    #endregion
}
