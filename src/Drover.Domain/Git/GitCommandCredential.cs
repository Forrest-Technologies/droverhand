namespace Drover.Domain.Git;

/// <summary>A credential for one account on one git host, as a single command in a sandbox is given it.</summary>
public sealed record GitCommandCredential(string Host, string Owner, GitCredential Credential);
