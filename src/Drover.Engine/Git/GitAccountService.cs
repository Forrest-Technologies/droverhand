namespace Drover.Engine.Git;

/// <summary>The result of a change to a connected git account. With neither an account nor a problem, there is no such account.</summary>
public sealed record GitAccountChange(GitAccountResponse? Account, string? Problem)
{
    public static GitAccountChange NotFound { get; } = new(null, null);

    public static GitAccountChange Refused(string problem) => new(null, problem);
}


/// <summary>How disconnecting an account went.</summary>
public enum GitDisconnected
{
    Done,
    NotFound,

    /// <summary>The account's token is private to another person, so only they may disconnect it.</summary>
    NotYours,
}


/// <summary>
/// The space's connected git accounts and which bots may use each. Owners and admins call it; every change is audited.
/// Nothing here talks to a host: a connection uses what a finished sign-in or token check already proved, held by
/// <see cref="GitSignIns"/>. A personal access token goes into the secret vault with the account that uses it and is
/// deleted with it. Runs inside the caller's tenant scope.
/// </summary>
public sealed class GitAccountService(
    GitAccountRepository accounts,
    BotRepository bots,
    GitSignIns signIns,
    ISecretVault vault,
    IEnumerable<IGitHost> hosts,
    PolicyService policy,
    AuditLog audit,
    TimeProvider time,
    ILogger<GitAccountService> logger)
{
    #region Private Fields

    public const string AuditTarget = "git_account";

    public const string TokenAccessProblem =
        "A personal access token cannot be narrowed for one bot: a bot given it gets everything the token allows. Give it as write to every repository, and limit the token itself at the host.";

    #endregion

    #region Public Methods

    public async Task<GitOverview> Overview(CancellationToken cancellationToken)
    {
        var found = await accounts.ListAccounts(cancellationToken);
        var botNames = await BotNames(cancellationToken);
        var people = await accounts.ListDisplayNames([.. found.Select(entry => entry.Account.ConnectedByUserId).Distinct()], cancellationToken);
        return new GitOverview(
            [.. hosts.OrderBy(host => host.DisplayName, StringComparer.Ordinal).Select(Summary)],
            [.. found.Select(entry => Response(entry, botNames, people))],
            policy.Deployment.GitTokens is GitTokenOwner.Person);
    }

    /// <summary>The ids of accounts at a host this space has connected, to mark them in a sign-in's choices.</summary>
    public async Task<HashSet<string>> ConnectedIds(string hostKind, Guid userId, CancellationToken cancellationToken) =>
        [.. (await accounts.ListAccounts(cancellationToken))
            .Where(entry => entry.Account.Host == hostKind && (!entry.Account.TokenIsPersonal || entry.Account.ConnectedByUserId == userId))
            .Select(entry => entry.Account.ExternalId)];

    public async Task<GitAccountChange> Connect(Guid spaceId, Guid actorUserId, ConnectGitAccountRequest request, CancellationToken cancellationToken)
    {
        if (request.AccountId is not { Length: > 0 } accountId
            || signIns.Choice(spaceId, actorUserId, request.AttemptId, accountId) is not var (host, found))
        {
            return GitAccountChange.Refused("That sign-in ended or could not find this account. Sign in again.");
        }

        if (GitRules.LabelProblem(request.Label?.Trim()) is { } labelProblem)
        {
            return GitAccountChange.Refused(labelProblem);
        }

        var token = signIns.ChosenToken(spaceId, actorUserId, request.AttemptId);
        var personal = token is not null && policy.Deployment.GitTokens is GitTokenOwner.Person;
        await accounts.LockSpaceAccounts(cancellationToken);

        if (await accounts.FindAccount(host.Kind, found.Id, personal ? actorUserId : null, cancellationToken) is not null)
        {
            return GitAccountChange.Refused($"{found.Login} is already connected.");
        }

        var limit = policy.Deployment.MaxGitAccountsPerSpace;

        if (await accounts.CountAccounts(cancellationToken) >= limit)
        {
            return GitAccountChange.Refused($"This space can connect up to {limit} Git accounts. Disconnect one first.");
        }

        var account = new GitAccount
        {
            Host = host.Kind,
            ExternalId = found.Id,
            Login = found.Login,
            Kind = found.Kind,
            ConnectedByUserId = actorUserId,
            ConnectedAt = time.GetUtcNow(),
        };

        if (token is not null)
        {
            account.Label = request.Label?.Trim() is { Length: > 0 } label ? label : null;
            account.TokenIsPersonal = personal;
            account.TokenSecretId = await vault.Store(SecretKind.GitToken, token, personal ? actorUserId : null, cancellationToken);
        }

        accounts.Add(account);
        audit.Record(actorUserId, "git_account.connected", AuditTarget, account.Id, null, Snapshot(account, []), About(account));
        logger.LogInformation("Git account {AccountId} connected", account.Id);
        return await Changed(account, [], cancellationToken);
    }

    /// <summary>Removes the account and every bot's use of it. The next command of those bots gets no credential for it.</summary>
    public async Task<GitDisconnected> Disconnect(Guid accountId, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (await accounts.GetAccount(accountId, cancellationToken) is not { } account)
        {
            return GitDisconnected.NotFound;
        }

        if (!MayChange(account, actorUserId))
        {
            return GitDisconnected.NotYours;
        }

        var before = Snapshot(account, await accounts.ListAccess(accountId, cancellationToken));
        accounts.Remove(account);

        if (account.TokenSecretId is { } secretId)
        {
            await vault.Delete(secretId, cancellationToken);
        }

        audit.Record(actorUserId, "git_account.disconnected", AuditTarget, account.Id, before, null, About(account));
        logger.LogInformation("Git account {AccountId} disconnected", account.Id);
        return GitDisconnected.Done;
    }

    /// <summary>Replaces which bots may use the account, with their repositories and access level.</summary>
    public async Task<GitAccountChange> SetAccess(Guid accountId, SetGitAccessRequest request, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (await accounts.GetAccount(accountId, cancellationToken) is not { } account)
        {
            return GitAccountChange.NotFound;
        }

        if (!MayChange(account, actorUserId))
        {
            return GitAccountChange.Refused(GitWords.NotYours);
        }

        var entries = request.Bots ?? [];

        if (Read(entries, accountId, actorUserId, account.TokenSecretId is not null, out var access) is { } problem)
        {
            return GitAccountChange.Refused(problem);
        }

        if (await bots.CountBots([.. access.Select(row => row.BotId)], cancellationToken) != access.Count)
        {
            return GitAccountChange.Refused("One of those bots is not in this space.");
        }

        var before = Snapshot(account, await accounts.ListAccess(accountId, cancellationToken));
        await accounts.SetAccess(accountId, access, cancellationToken);
        audit.Record(actorUserId, "git_account.access_changed", AuditTarget, account.Id, before, Snapshot(account, access), About(account));
        return await Changed(account, access, cancellationToken);
    }

    /// <summary>The accounts one bot may use, or null when there is no such bot.</summary>
    public async Task<List<BotGitAccessResponse>?> AccessForBot(Guid botId, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is null)
        {
            return null;
        }

        return [.. (await accounts.ListAccessForBot(botId, cancellationToken)).Select(entry => new BotGitAccessResponse(
            entry.Account.Host,
            HostName(entry.Account.Host),
            entry.Account.Login,
            entry.Access.Access.ToWireName(),
            entry.Access.Repositories))];
    }

    #endregion

    #region Validation

    private string? Read(IReadOnlyList<GitBotAccessRequest> entries, Guid accountId, Guid actorUserId, bool byToken, out List<GitAccess> access)
    {
        access = [];

        if (entries.Count > GitRules.MaxBots)
        {
            return $"You can give an account to up to {GitRules.MaxBots} bots.";
        }

        if (entries.Select(entry => entry.BotId).Distinct().Count() != entries.Count)
        {
            return "List each bot only once.";
        }

        var now = time.GetUtcNow();

        foreach (var entry in entries)
        {
            if (!TryParseAccess(entry.Access, out var level))
            {
                return "Choose read or write access.";
            }

            List<string> repositories = [.. (entry.Repositories ?? []).Select(GitRules.NormalizeRepository).Where(name => name.Length > 0).Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal)];

            if (GitRules.RepositoriesProblem(repositories) is { } problem)
            {
                return problem;
            }

            // A host cannot narrow a personal access token, so a bot given one gets everything the token allows.
            // Stating "read" or a few repositories would promise a limit nothing enforces.
            if (byToken && (level is not GitAccessLevel.Write || repositories.Count > 0))
            {
                return TokenAccessProblem;
            }

            access.Add(new GitAccess
            {
                GitAccountId = accountId,
                BotId = entry.BotId,
                Access = level,
                Repositories = repositories,
                GrantedByUserId = actorUserId,
                GrantedAt = now,
            });
        }

        return null;
    }

    private static bool TryParseAccess(string? text, out GitAccessLevel level)
    {
        level = text switch
        {
            "read" => GitAccessLevel.Read,
            "write" => GitAccessLevel.Write,
            _ => (GitAccessLevel)(-1),
        };
        return Enum.IsDefined(level);
    }

    #endregion

    #region Private Methods

    /// <summary>The account as it now stands, built from what was just written: the change is saved when the scope commits.</summary>
    private async Task<GitAccountChange> Changed(GitAccount account, IReadOnlyList<GitAccess> access, CancellationToken cancellationToken)
    {
        var botNames = await BotNames(cancellationToken);
        var people = await accounts.ListDisplayNames([account.ConnectedByUserId], cancellationToken);
        return new GitAccountChange(Response(new GitAccountWithAccess(account, access), botNames, people), null);
    }

    /// <summary>A token private to one person is changed by that person alone; everything else by any owner or admin.</summary>
    private static bool MayChange(GitAccount account, Guid actorUserId) => !account.TokenIsPersonal || account.ConnectedByUserId == actorUserId;

    private async Task<Dictionary<Guid, string>> BotNames(CancellationToken cancellationToken) =>
        (await bots.ListBotsWithRemoved(cancellationToken)).ToDictionary(bot => bot.Id, bot => bot.Name);

    private GitAccountResponse Response(GitAccountWithAccess entry, Dictionary<Guid, string> botNames, Dictionary<Guid, string> people) =>
        new(
            entry.Account.Id,
            entry.Account.Host,
            HostName(entry.Account.Host),
            entry.Account.Login,
            entry.Account.Kind.ToWireName(),
            entry.Account.TokenSecretId is not null,
            entry.Account.Label,
            entry.Account.TokenIsPersonal,
            people.GetValueOrDefault(entry.Account.ConnectedByUserId),
            entry.Account.ConnectedAt,
            [.. entry.Access
                .Select(row => new GitBotAccessResponse(row.BotId, botNames.GetValueOrDefault(row.BotId, "A removed bot"), row.Access.ToWireName(), row.Repositories))
                .OrderBy(row => row.BotName, StringComparer.CurrentCultureIgnoreCase)]);

    private static GitHostSummary Summary(IGitHost host) =>
        new(host.Kind, host.DisplayName, host.GitHost, host.SetupProblem, host.InstallAddress?.AbsoluteUri, host.AcceptsTokens);

    private string HostName(string kind) => hosts.FirstOrDefault(host => host.Kind == kind)?.DisplayName ?? kind;

    private static JsonObject Snapshot(GitAccount account, IReadOnlyList<GitAccess> access) =>
        AuditLog.Snapshot(new
        {
            account.Host,
            account.Login,
            account.ExternalId,
            Auth = account.TokenSecretId is null ? "app" : account.TokenIsPersonal ? "personal token" : "token",
            account.Label,
            Bots = string.Join(
                ", ",
                access.OrderBy(row => row.BotId).Select(row =>
                    $"{row.BotId} {row.Access.ToWireName()}{(row.Repositories.Count == 0 ? " all" : $" {string.Join(' ', row.Repositories)}")}")),
        });

    private static JsonObject About(GitAccount account) => new() { ["host"] = account.Host, ["login"] = account.Login };

    #endregion
}
