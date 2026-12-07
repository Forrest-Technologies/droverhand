namespace Drover.Domain.Git;

/// <summary>
/// A bot's use of a connected git account: which repositories, and whether it may write. A bot with no row has no
/// access. Only owners and admins give it; a bot cannot give it to another.
/// </summary>
public sealed class GitAccess : ISpaceOwned
{
    #region Properties

    public Guid SpaceId { get; set; }

    public Guid GitAccountId { get; set; }

    public Guid BotId { get; set; }

    public GitAccessLevel Access { get; set; }

    /// <summary>Repository names without the owner, lowercased. Empty means every repository the account lets this server reach.</summary>
    public List<string> Repositories { get; set; } = [];

    public Guid GrantedByUserId { get; set; }

    public DateTimeOffset GrantedAt { get; set; }

    #endregion

    #region Public Methods

    public override string ToString() => $"{nameof(GitAccess)} {Access} for bot {BotId}";

    #endregion
}
