namespace Drover.Domain.Git;

/// <summary>A repository in a connected account, by its name without the owner.</summary>
public sealed record GitRepository(string Name, bool IsPrivate);
