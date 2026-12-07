namespace Drover.Engine.Git;

/// <summary>
/// What one sandbox command is given for git: the environment that carries the bot's credentials, and the secret
/// values in it, which the command's output is scrubbed of.
/// </summary>
public sealed record GitCommandAccess(IReadOnlyDictionary<string, string> Environment, IReadOnlyList<string> Secrets)
{
    public static GitCommandAccess None { get; } = new(new Dictionary<string, string>(), []);
}


/// <summary>
/// Calls git hosts for connected accounts, outside any request's transaction: each read of the database is its own
/// short tenant transaction, closed before a host is asked.
/// </summary>
/// <remarks>
/// A credential is issued per bot, account, access level and repository list, and reused while it has more than
/// <see cref="ReuseMargin"/> left, so a burst of commands asks the host once. Credentials live in this process's memory
/// only and are never stored, logged, or returned by an endpoint. A bot whose access was changed or removed gets the
/// new answer on its next command, because access is read every time and the cache key holds what was granted.
/// An account reached with a personal access token asks no host: the token is revealed from the vault in the same
/// short transaction that reads the access, and is itself the credential. It is never narrowed or expired here.
/// </remarks>
public sealed class GitHostAccess(IEnumerable<IGitHost> hosts, TimeProvider time, ILogger<GitHostAccess> logger)
{
    #region Private Fields

    /// <summary>When a token's credential is said to end. The token does not expire on its own; this only bounds how long one value is reused.</summary>
    private static readonly TimeSpan tokenCredentialLifetime = TimeSpan.FromHours(1);

    /// <summary>A cached credential with less than this left is replaced, so none runs out under a long command.</summary>
    public static readonly TimeSpan ReuseMargin = TimeSpan.FromMinutes(20);

    private readonly ConcurrentDictionary<string, GitCredential> issued = new(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>
    /// The git environment for one command a bot runs in its sandbox. An account its host cannot serve right now is
    /// left out, and git then asks for that account as it would with no access; the command itself still runs.
    /// </summary>
    public async Task<GitCommandAccess> ForCommand(RunTenant tenant, Guid botId, CancellationToken cancellationToken)
    {
        var (access, tokens) = await tenant.Transact(
            async services =>
            {
                var found = await services.GetRequiredService<GitAccountRepository>().ListAccessForBot(botId, cancellationToken);
                return (found, await RevealTokens(services.GetRequiredService<ISecretVault>(), found, tenant.UserId, cancellationToken));
            },
            cancellationToken);

        if (access.Count == 0)
        {
            return GitCommandAccess.None;
        }

        Prune();
        List<GitCommandCredential> credentials = [];

        foreach (var entry in access)
        {
            if (Host(entry.Account.Host) is not { } host)
            {
                continue;
            }

            if (entry.Account.TokenSecretId is not null)
            {
                if (tokens.GetValueOrDefault(entry.Account.Id) is { } token)
                {
                    credentials.Add(new GitCommandCredential(host.GitHost, entry.Account.Login, new GitCredential(entry.Account.Login, token, time.GetUtcNow() + tokenCredentialLifetime)));
                }
            }
            else if (host.SetupProblem is null && await Credential(tenant.SpaceId, host, entry, cancellationToken) is { } credential)
            {
                credentials.Add(new GitCommandCredential(host.GitHost, entry.Account.Login, credential));
            }
        }

        return new GitCommandAccess(GitCommandEnvironment.Build(credentials), [.. credentials.Select(credential => credential.Credential.Password)]);
    }

    /// <summary>The repositories this server may reach in an account, or null when the space has no such account.</summary>
    public async Task<IReadOnlyList<GitRepository>?> ListRepositories(RunTenant tenant, Guid accountId, CancellationToken cancellationToken)
    {
        var account = await tenant.Transact(
            services => services.GetRequiredService<GitAccountRepository>().GetAccount(accountId, cancellationToken),
            cancellationToken);

        if (account is null)
        {
            return null;
        }

        var host = Host(account.Host)
            ?? throw new GitHostException(GitHostFailure.NotSetUp, "This server no longer offers that git host.");

        if (account.TokenSecretId is not { } secretId)
        {
            return await host.ListRepositories(account.ExternalId, cancellationToken);
        }

        if (account.TokenIsPersonal && account.ConnectedByUserId != tenant.UserId)
        {
            throw new GitHostException(GitHostFailure.Refused, "That token is private to the person who connected it, so only they can see what it reaches.");
        }

        var token = await tenant.Transact(
            services => services.GetRequiredService<ISecretVault>().Reveal(secretId, cancellationToken),
            cancellationToken);
        return await host.ListTokenRepositories(token, account.Login, cancellationToken);
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The token of each token account in the list, by account id. A token private to another person is left out
    /// without a word: it is theirs, and the vault would not reveal it here anyway. A token the vault cannot reveal
    /// is left out too, with a warning.
    /// </summary>
    private async Task<Dictionary<Guid, string>> RevealTokens(ISecretVault vault, IReadOnlyList<GitAccessForBot> access, Guid userId, CancellationToken cancellationToken)
    {
        Dictionary<Guid, string> tokens = [];

        foreach (var account in access.Select(entry => entry.Account)
            .Where(account => account.TokenSecretId is not null && (!account.TokenIsPersonal || account.ConnectedByUserId == userId)))
        {
            try
            {
                tokens[account.Id] = await vault.Reveal(account.TokenSecretId!.Value, cancellationToken);
            }
            catch (Exception failure) when (failure is KeyNotFoundException or CryptographicException)
            {
                logger.LogWarning("The token of git account {AccountId} cannot be read, so its bots get no credential for it", account.Id);
            }
        }

        return tokens;
    }

    private IGitHost? Host(string kind) => hosts.FirstOrDefault(host => host.Kind == kind);

    private async Task<GitCredential?> Credential(Guid spaceId, IGitHost host, GitAccessForBot entry, CancellationToken cancellationToken)
    {
        var key = string.Join(
            '|',
            spaceId,
            entry.Account.Id,
            entry.Account.ExternalId,
            entry.Access.BotId,
            entry.Access.Access,
            string.Join(',', entry.Access.Repositories));

        if (issued.TryGetValue(key, out var cached) && cached.ExpiresAt - time.GetUtcNow() > ReuseMargin)
        {
            return cached;
        }

        try
        {
            var credential = await host.IssueCredential(
                new GitCredentialRequest(entry.Account.ExternalId, entry.Access.Repositories, entry.Access.Access),
                cancellationToken);
            issued[key] = credential;
            return credential;
        }
        catch (GitHostException failure)
        {
            logger.LogWarning(
                "No {Host} credential for git account {AccountId} and bot {BotId}: {Failure}",
                host.Kind,
                entry.Account.Id,
                entry.Access.BotId,
                failure.Failure);
            return null;
        }
    }

    private void Prune()
    {
        var now = time.GetUtcNow();

        foreach (var stale in issued.Where(pair => pair.Value.ExpiresAt <= now))
        {
            issued.TryRemove(stale.Key, out _);
        }
    }

    #endregion
}
