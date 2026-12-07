namespace Drover.Server.Tests.Support;

/// <summary>
/// A git host in memory. A sign-in is approved on the first poll with <see cref="Accounts"/>; each credential is a new
/// generated value, and every request for one is kept so tests can see what was asked. <see cref="ValidToken"/> is the
/// one personal access token it accepts, and it reaches <see cref="TokenOwners"/>.
/// </summary>
public sealed class FakeGitHost : IGitHost
{
    #region Private Fields

    public const string DeviceCode = "fake-device-code-31d7";

    public const string ValidToken = "fake-personal-token-9b42";

    #endregion

    #region Properties

    public string Kind => "fakegit";

    public string DisplayName => "Test host";

    public string GitHost => "git.example.test";

    public string? SetupProblem { get; set; }

    public Uri? InstallAddress => new("https://git.example.test/apps/drover/install");

    public IReadOnlyList<GitHostAccount> Accounts { get; set; } = [new("101", "barn-works", GitAccountKind.Organization)];

    public bool Approved { get; set; } = true;

    public bool AcceptsTokens { get; set; } = true;

    public IReadOnlyList<GitHostAccount> TokenOwners { get; set; } =
        [new(GitRules.TokenAccountId("barn-works"), "barn-works", GitAccountKind.Organization), new(GitRules.TokenAccountId("alice"), "alice", GitAccountKind.User)];

    /// <summary>Every token the host was asked to check or list with, to see which one it saw.</summary>
    public ConcurrentQueue<string> TokensSeen { get; } = new();

    public ConcurrentQueue<GitCredentialRequest> Requests { get; } = new();

    public ConcurrentQueue<GitCredential> Issued { get; } = new();

    #endregion

    #region Interface Implementations

    public Task<GitSignInStep> BeginSignIn(CancellationToken cancellationToken) =>
        SetupProblem is { } problem
            ? throw new GitHostException(GitHostFailure.NotSetUp, problem)
            : Task.FromResult(new GitSignInStep(new Uri("https://git.example.test/device"), "ABCD-1234", DeviceCode, TimeSpan.Zero, TimeSpan.FromMinutes(10)));

    public Task<GitSignInPoll> PollSignIn(string deviceCode, CancellationToken cancellationToken) =>
        Task.FromResult(deviceCode == DeviceCode && Approved ? new GitSignInPoll(GitSignInState.Done, Accounts) : GitSignInPoll.Waiting);

    public Task<IReadOnlyList<GitHostAccount>> ListTokenAccounts(string token, CancellationToken cancellationToken)
    {
        TokensSeen.Enqueue(token);
        return token == ValidToken
            ? Task.FromResult(TokenOwners)
            : throw new GitHostException(GitHostFailure.Refused, "The test host did not accept that token.");
    }

    public Task<IReadOnlyList<GitRepository>> ListTokenRepositories(string token, string login, CancellationToken cancellationToken)
    {
        TokensSeen.Enqueue(token);
        return token == ValidToken
            ? Task.FromResult<IReadOnlyList<GitRepository>>([new($"{login}-api", false)])
            : throw new GitHostException(GitHostFailure.Refused, "The test host did not accept that token.");
    }

    public Task<IReadOnlyList<GitRepository>> ListRepositories(string accountId, CancellationToken cancellationToken) =>
        Task.FromResult<IReadOnlyList<GitRepository>>([new("api", false), new("website", true)]);

    public Task<GitCredential> IssueCredential(GitCredentialRequest request, CancellationToken cancellationToken)
    {
        Requests.Enqueue(request);
        var credential = new GitCredential("x-access-token", $"fake-git-{Convert.ToHexString(RandomNumberGenerator.GetBytes(16)).ToLowerInvariant()}", DateTimeOffset.UtcNow.AddHours(1));
        Issued.Enqueue(credential);
        return Task.FromResult(credential);
    }

    #endregion
}
