namespace Drover.Domain.Git;

/// <summary>
/// A short-lived credential for git over HTTPS. <see cref="Password"/> is a secret: it never goes to a log, an event,
/// an exception, a tool argument or the model.
/// </summary>
public sealed record GitCredential(string Username, string Password, DateTimeOffset ExpiresAt)
{
    public override string ToString() => $"{nameof(GitCredential)} for {Username} until {ExpiresAt:O}";
}
