namespace Drover.Contracts.Git;

/// <summary>
/// A git host this server knows: whether its operator set it up, and if not, what is missing in plain words.
/// <see cref="InstallAddress"/> is where a person adds this server's app to another account at the host.
/// <see cref="AcceptsPersonalAccess"/> says a person may connect with a personal access token, which needs no setup.
/// </summary>
public sealed record GitHostSummary(string Kind, string DisplayName, string GitHost, string? SetupProblem, string? InstallAddress, bool AcceptsPersonalAccess);

/// <summary>A bot's use of a connected account. An empty repository list means every repository the account lets this server reach.</summary>
public sealed record GitBotAccessResponse(Guid BotId, string BotName, string Access, IReadOnlyList<string> Repositories);

/// <summary>
/// A connected account at a git host, with the bots that may use it. <see cref="UsesPersonalAccess"/> is true when it is reached
/// with a personal access token, which the host cannot narrow per bot: a bot given it gets all the token allows, so
/// its bots' access is always write to every repository. <see cref="Label"/> is the name its person gave the token.
/// <see cref="IsPersonal"/> says the token is private to <see cref="ConnectedBy"/>: only that person's runs use it and
/// only they may change it. No response ever carries a credential.
/// </summary>
public sealed record GitAccountResponse(
    Guid Id,
    string Host,
    string HostName,
    string Login,
    string Kind,
    bool UsesPersonalAccess,
    string? Label,
    bool IsPersonal,
    string? ConnectedBy,
    DateTimeOffset ConnectedAt,
    IReadOnlyList<GitBotAccessResponse> Bots);

/// <summary>
/// Everything the git setup screen shows: the hosts this server offers and the space's connected accounts.
/// <see cref="PersonalAccessIsPrivate"/> says a token pasted here stays private to the person who pastes it.
/// </summary>
public sealed record GitOverview(IReadOnlyList<GitHostSummary> Hosts, IReadOnlyList<GitAccountResponse> Accounts, bool PersonalAccessIsPrivate = false);
