namespace Drover.Domain.Git;

/// <summary>
/// An account at the host that this server's registration can reach and the signed-in person may connect: a person's
/// own account or an organization. <see cref="Id"/> is the host's id for this server's access to it.
/// </summary>
public sealed record GitHostAccount(string Id, string Login, GitAccountKind Kind);
