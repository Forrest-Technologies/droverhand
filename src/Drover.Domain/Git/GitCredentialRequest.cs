namespace Drover.Domain.Git;

/// <summary>
/// What a credential is for: one connected account, the repositories in it (all that the account lets this server
/// reach when empty), and whether it may write.
/// </summary>
public sealed record GitCredentialRequest(string AccountId, IReadOnlyList<string> Repositories, GitAccessLevel Access);
