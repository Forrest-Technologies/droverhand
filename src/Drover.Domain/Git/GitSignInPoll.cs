namespace Drover.Domain.Git;

/// <summary>What one look at a device sign-in found. <see cref="Accounts"/> is filled only when it is done.</summary>
public sealed record GitSignInPoll(GitSignInState State, IReadOnlyList<GitHostAccount> Accounts)
{
    public static GitSignInPoll Waiting { get; } = new(GitSignInState.Waiting, []);

    public static GitSignInPoll SlowDown { get; } = new(GitSignInState.SlowDown, []);

    public static GitSignInPoll Refused { get; } = new(GitSignInState.Refused, []);

    public static GitSignInPoll Expired { get; } = new(GitSignInState.Expired, []);
}
