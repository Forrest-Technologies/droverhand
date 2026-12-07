namespace Drover.Domain.Git;

/// <summary>
/// A git hosting service a space connects accounts from, such as GitHub. A person signs in once to prove they may use
/// an account; no token of theirs is kept. Afterwards the host issues short-lived credentials for one bot's chosen
/// repositories and access level, minted from the operator's own registration with the host.
/// Failures are <see cref="GitHostException"/>; no vendor type leaves the adapter.
/// </summary>
public interface IGitHost
{
    /// <summary>The stored name of this host, such as <c>github</c>.</summary>
    string Kind { get; }

    /// <summary>The name a person reads, such as <c>GitHub</c>.</summary>
    string DisplayName { get; }

    /// <summary>The host name git talks to over HTTPS, such as <c>github.com</c>.</summary>
    string GitHost { get; }

    /// <summary>What the operator has not set up yet, in plain words, or null when the host is ready.</summary>
    string? SetupProblem { get; }

    /// <summary>Where a person adds this server's registration to another account on the host, when the host has such a page.</summary>
    Uri? InstallAddress { get; }

    /// <summary>Starts a device sign-in: the person opens an address and types a code there.</summary>
    Task<GitSignInStep> BeginSignIn(CancellationToken cancellationToken);

    /// <summary>
    /// Asks once whether the person has approved. When they have, the result lists the accounts they may connect and
    /// the person's own token is dropped.
    /// </summary>
    Task<GitSignInPoll> PollSignIn(string deviceCode, CancellationToken cancellationToken);

    /// <summary>
    /// Whether a person may connect accounts with a personal access token instead of this server's registration. It
    /// needs nothing set up by the operator.
    /// </summary>
    bool AcceptsTokens { get; }

    /// <summary>
    /// Checks a personal access token with the host and lists the accounts it reaches: the person's own and every
    /// organization or owner whose repositories it can read. Each <see cref="GitHostAccount.Id"/> is
    /// <see cref="GitRules.TokenAccountId"/>. The token is used for these calls only and never kept here.
    /// </summary>
    Task<IReadOnlyList<GitHostAccount>> ListTokenAccounts(string token, CancellationToken cancellationToken);

    /// <summary>The repositories a personal access token reaches in one owner's account, by name without the owner.</summary>
    Task<IReadOnlyList<GitRepository>> ListTokenRepositories(string token, string login, CancellationToken cancellationToken);

    /// <summary>The repositories this server may reach in an account, by name without the owner.</summary>
    Task<IReadOnlyList<GitRepository>> ListRepositories(string accountId, CancellationToken cancellationToken);

    /// <summary>A credential for exactly these repositories and this access level, which expires on its own.</summary>
    Task<GitCredential> IssueCredential(GitCredentialRequest request, CancellationToken cancellationToken);
}
