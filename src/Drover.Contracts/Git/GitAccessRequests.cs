namespace Drover.Contracts.Git;

/// <summary>Input: one bot's use of an account. <see cref="Access"/> is <c>read</c> or <c>write</c>; no repositories means all.</summary>
public sealed record GitBotAccessRequest(Guid BotId, string? Access, IReadOnlyList<string>? Repositories);

/// <summary>Input: every bot that may use an account. A bot left out loses its access.</summary>
public sealed record SetGitAccessRequest(IReadOnlyList<GitBotAccessRequest>? Bots);

/// <summary>A repository in a connected account, by name without the owner.</summary>
public sealed record GitRepositoryResponse(string Name, bool IsPrivate);

/// <summary>A connected account one bot may use, as the bot editor shows it.</summary>
public sealed record BotGitAccessResponse(string Host, string HostName, string Login, string Access, IReadOnlyList<string> Repositories);
