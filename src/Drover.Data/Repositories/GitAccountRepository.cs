namespace Drover.Data.Repositories;

/// <summary>A connected git account with every bot's use of it.</summary>
public sealed record GitAccountWithAccess(GitAccount Account, IReadOnlyList<GitAccess> Access);


/// <summary>One bot's use of one connected account.</summary>
public sealed record GitAccessForBot(GitAccount Account, GitAccess Access);


/// <summary>Connected git accounts and which bots may use each. The caller owns the tenant scope and commits it.</summary>
public sealed class GitAccountRepository(DroverDbContext db)
{
    #region Private Fields

    // Mixed into the advisory lock key so it cannot collide with another lock taken on the same space.
    private const long AccountLockSeed = 0x44524F56_4552000B;

    #endregion

    #region Public Methods

    public void Add(GitAccount account) => db.GitAccounts.Add(account);

    public void Remove(GitAccount account) => db.GitAccounts.Remove(account);

    /// <summary>Holds the space's git accounts still until the transaction ends, so two connections count one after the other.</summary>
    public Task LockSpaceAccounts(CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, {AccountLockSeed}))",
            cancellationToken);

    public Task<int> CountAccounts(CancellationToken cancellationToken) => db.GitAccounts.CountAsync(cancellationToken);

    /// <summary>The tracked row, or null when it does not exist or row-level security hides it.</summary>
    public Task<GitAccount?> GetAccount(Guid id, CancellationToken cancellationToken) =>
        db.GitAccounts.SingleOrDefaultAsync(account => account.Id == id, cancellationToken);

    /// <summary>
    /// An account that already stands in the way of connecting this one. With <paramref name="personalFor"/> set, the
    /// new account is a token private to that person, so another person's private token for it does not count.
    /// </summary>
    public Task<GitAccount?> FindAccount(string host, string externalId, Guid? personalFor, CancellationToken cancellationToken) =>
        db.GitAccounts.AsNoTracking()
            .FirstOrDefaultAsync(
                account => account.Host == host
                    && account.ExternalId == externalId
                    && (personalFor == null || !account.TokenIsPersonal || account.ConnectedByUserId == personalFor),
                cancellationToken);

    public async Task<List<GitAccountWithAccess>> ListAccounts(CancellationToken cancellationToken)
    {
        var accounts = await db.GitAccounts.AsNoTracking()
            .OrderBy(account => account.Host)
            .ThenBy(account => account.Login)
            .ThenBy(account => account.Id)
            .ToListAsync(cancellationToken);
        var access = await db.GitAccess.AsNoTracking().ToListAsync(cancellationToken);
        var byAccount = access.ToLookup(row => row.GitAccountId);
        return [.. accounts.Select(account => new GitAccountWithAccess(account, [.. byAccount[account.Id]]))];
    }

    public Task<List<GitAccess>> ListAccess(Guid accountId, CancellationToken cancellationToken) =>
        db.GitAccess.AsNoTracking()
            .Where(row => row.GitAccountId == accountId)
            .ToListAsync(cancellationToken);

    /// <summary>Replaces every bot's use of an account.</summary>
    public async Task SetAccess(Guid accountId, IReadOnlyList<GitAccess> access, CancellationToken cancellationToken)
    {
        await db.GitAccess.Where(row => row.GitAccountId == accountId).ExecuteDeleteAsync(cancellationToken);
        db.GitAccess.AddRange(access);
    }

    /// <summary>The accounts a bot may use, with its access to each, in a stable order.</summary>
    public async Task<List<GitAccessForBot>> ListAccessForBot(Guid botId, CancellationToken cancellationToken)
    {
        var rows = await db.GitAccess.AsNoTracking()
            .Where(row => row.BotId == botId)
            .Join(db.GitAccounts.AsNoTracking(), row => row.GitAccountId, account => account.Id, (row, account) => new { row, account })
            .OrderBy(pair => pair.account.Host)
            .ThenBy(pair => pair.account.Login)
            .ToListAsync(cancellationToken);
        return [.. rows.Select(pair => new GitAccessForBot(pair.account, pair.row))];
    }

    /// <summary>The display names of these people, for those the caller may read: fellow members of the space.</summary>
    public Task<Dictionary<Guid, string>> ListDisplayNames(IReadOnlyCollection<Guid> userIds, CancellationToken cancellationToken) =>
        db.UserProfiles.AsNoTracking()
            .Where(profile => userIds.Contains(profile.UserId))
            .ToDictionaryAsync(profile => profile.UserId, profile => profile.DisplayName, cancellationToken);

    #endregion
}
