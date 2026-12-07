namespace Drover.Domain.Phone;

/// <summary>
/// One phone provider connected to a space, its kind, and its key in the vault. Only a connection that passed its
/// last test offers tools for its provider's capabilities. Space-owned; unique per space and kind.
/// </summary>
public sealed class PhoneConnection : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    /// <summary>The provider kind this connection uses, for example "bland".</summary>
    public required string Kind { get; set; }

    /// <summary>The key in the vault. A plain column, not a foreign key, as for a model connection.</summary>
    public Guid? KeySecretId { get; set; }

    public ConnectionStatus Status { get; set; } = ConnectionStatus.Pending;

    public DateTimeOffset? TestedAt { get; set; }

    /// <summary>What the last failed test said, in the words the failure maps to. Never the key or the provider's own text.</summary>
    public string? LastError { get; set; }

    public Guid? CreatedByUserId { get; set; }

    public DateTimeOffset CreatedAt { get; set; }

    public DateTimeOffset UpdatedAt { get; set; }

    #endregion
}
