namespace Drover.Domain.Git;

/// <summary>
/// An account at a git host that a space has connected, such as a GitHub organization. An app account stores no
/// credential: the host issues a short-lived one per use from the operator's registration. A token account keeps a
/// personal access token in the secret vault, named by <see cref="TokenSecretId"/>. Who may use either is
/// <see cref="GitAccess"/>.
/// </summary>
public sealed class GitAccount : ISpaceOwned
{
    #region Properties

    public Guid Id { get; set; } = Guid.CreateVersion7();

    public Guid SpaceId { get; set; }

    /// <summary>The host's <see cref="IGitHost.Kind"/>, such as <c>github</c>.</summary>
    public required string Host { get; set; }

    /// <summary>The host's id for this server's access to the account.</summary>
    public required string ExternalId { get; set; }

    /// <summary>The account's name at the host, lowercased, as <see cref="GitRules.LoginPattern"/> allows.</summary>
    public required string Login { get; set; }

    public GitAccountKind Kind { get; set; }

    /// <summary>
    /// The vault secret (<c>git_token</c>) holding the personal access token this account is reached with, or null
    /// when it is reached through the operator's host app. A token cannot be narrowed per bot: a bot given this
    /// account gets whatever the token allows.
    /// </summary>
    public Guid? TokenSecretId { get; set; }

    /// <summary>
    /// True when the token is private to <see cref="ConnectedByUserId"/>: the vault reveals it only in that person's
    /// runs, and only that person may change or disconnect the account. False for a token the space shares.
    /// </summary>
    public bool TokenIsPersonal { get; set; }

    /// <summary>A name the person gave the token, such as "Client work", so two tokens for one account are told apart. Null when unnamed.</summary>
    public string? Label { get; set; }

    public Guid ConnectedByUserId { get; set; }

    public DateTimeOffset ConnectedAt { get; set; }

    #endregion

    #region Public Methods

    public override string ToString() => $"{nameof(GitAccount)} {Host}/{Login}";

    #endregion
}
