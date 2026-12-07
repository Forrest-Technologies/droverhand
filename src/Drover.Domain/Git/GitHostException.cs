namespace Drover.Domain.Git;

/// <summary>
/// A git host failed. The message is the adapter's own plain words for a person. It never holds a token, a code, or
/// the host's answer.
/// </summary>
public sealed class GitHostException(GitHostFailure failure, string message, Exception? inner = null)
    : Exception(message, inner)
{
    public GitHostFailure Failure { get; } = failure;
}
