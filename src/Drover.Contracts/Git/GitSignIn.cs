namespace Drover.Contracts.Git;

/// <summary>Input: which host to sign in to, by <see cref="GitHostSummary.Kind"/>.</summary>
public sealed record StartGitSignInRequest(string? Host);

/// <summary>
/// A sign-in under way. The person opens <see cref="VerificationAddress"/> and types <see cref="UserCode"/> there.
/// The code that finishes the sign-in stays on the server.
/// </summary>
public sealed record GitSignInStarted(Guid AttemptId, string VerificationAddress, string UserCode, DateTimeOffset ExpiresAt, int IntervalSeconds);

/// <summary>An account the signed-in person may connect, and whether this space already has it.</summary>
public sealed record GitSignInAccount(string Id, string Login, string Kind, bool Connected);

/// <summary>
/// Where a sign-in stands: <c>waiting</c>, <c>done</c>, <c>refused</c> or <c>expired</c>. Once done,
/// <see cref="Accounts"/> lists what the person may connect. <see cref="Problem"/> is a sentence when it failed.
/// </summary>
public sealed record GitSignInProgress(string State, IReadOnlyList<GitSignInAccount> Accounts, string? Problem);

/// <summary>Input: connect one account a finished sign-in found. <see cref="Label"/> names a token, and is ignored for an app account.</summary>
public sealed record ConnectGitAccountRequest(Guid AttemptId, string? AccountId, string? Label = null);

/// <summary>
/// Input only: a personal access token to check at a host, by <see cref="GitHostSummary.Kind"/>. The server keeps it in
/// memory for a short choice and then in the secret vault with the account connected from it. Never part of a response.
/// </summary>
public sealed record CheckGitTokenRequest(string? Host, string? Token)
{
    public override string ToString() => nameof(CheckGitTokenRequest);
}

/// <summary>
/// The accounts a personal access token reaches. Connect one with <see cref="ConnectGitAccountRequest"/> and this
/// <see cref="AttemptId"/>, as after a sign-in.
/// </summary>
public sealed record GitTokenChecked(Guid AttemptId, IReadOnlyList<GitSignInAccount> Accounts);
