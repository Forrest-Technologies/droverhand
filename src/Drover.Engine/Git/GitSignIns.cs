namespace Drover.Engine.Git;

/// <summary>What starting a git sign-in came to: where the person goes and the code they type, or a sentence saying why not.</summary>
public sealed record GitSignInBegun(Guid AttemptId, Uri? Address, string? UserCode, DateTimeOffset ExpiresAt, TimeSpan Interval, string? Problem);


/// <summary>
/// Where a git sign-in stands for the person who started it. A null <see cref="State"/> means no attempt of theirs has
/// that id. <see cref="Accounts"/> is filled once it is done.
/// </summary>
public sealed record GitSignInLook(GitSignInState? State, string? HostKind, IReadOnlyList<GitHostAccount> Accounts, string? Problem)
{
    public static GitSignInLook NotFound { get; } = new(null, null, [], null);
}


/// <summary>What checking a pasted personal access token came to: the accounts it reaches, or a sentence saying why not.</summary>
public sealed record GitTokenLook(Guid AttemptId, IReadOnlyList<GitHostAccount> Accounts, string? Problem);


/// <summary>
/// Device sign-ins to git hosts, and personal access tokens a person pastes instead. A person proves at the host which accounts they may connect; the host's answer is
/// kept here, in this process, only long enough for them to choose. No token of theirs is kept: the adapter drops it
/// once it has listed the accounts. A pasted token is the exception: it is held here, in memory, for the same short
/// choice, because connecting an account stores it in the vault; it is dropped when the attempt ends or is replaced.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>An attempt belongs to one person in one space. Anyone else is told it does not exist.</item>
/// <item>One person has at most one attempt per host in a space; starting another ends the first.</item>
/// <item>The host is asked at most once per its interval, however often the person's device looks.</item>
/// <item>The device code never leaves this class except to the host.</item>
/// </list>
/// </remarks>
public sealed class GitSignIns(IEnumerable<IGitHost> hosts, TimeProvider time, ILogger<GitSignIns> logger)
{
    #region Private Fields

    /// <summary>How long a person has to choose accounts once the host has answered.</summary>
    public static readonly TimeSpan ChoiceLifetime = TimeSpan.FromMinutes(10);

    /// <summary>What a slow-down adds to the wait between polls.</summary>
    public static readonly TimeSpan SlowDownStep = TimeSpan.FromSeconds(5);

    private readonly ConcurrentDictionary<Guid, Attempt> attempts = new();

    #endregion

    #region Public Methods

    public async Task<GitSignInBegun> Begin(Guid spaceId, Guid userId, string hostKind, CancellationToken cancellationToken)
    {
        Sweep();

        if (hosts.FirstOrDefault(host => host.Kind == hostKind) is not { } host)
        {
            return Refused("This server does not offer that Git host.");
        }

        if (host.SetupProblem is { } setup)
        {
            return Refused(setup);
        }

        GitSignInStep step;

        try
        {
            step = await host.BeginSignIn(cancellationToken);
        }
        catch (GitHostException failure)
        {
            logger.LogInformation("A {Host} sign-in could not start: {Failure}", host.Kind, failure.Failure);
            return Refused(failure.Message);
        }

        foreach (var earlier in attempts.Where(pair => pair.Value.SpaceId == spaceId && pair.Value.UserId == userId && pair.Value.Host.Kind == hostKind))
        {
            attempts.TryRemove(earlier.Key, out _);
        }

        var now = time.GetUtcNow();
        var attempt = new Attempt(spaceId, userId, host, step.DeviceCode)
        {
            Interval = step.Interval,
            NextPollAt = now + step.Interval,
            ExpiresAt = now + step.Lifetime,
        };
        var id = Guid.CreateVersion7();
        attempts[id] = attempt;
        return new GitSignInBegun(id, step.VerificationAddress, step.UserCode, attempt.ExpiresAt, step.Interval, null);
    }

    /// <summary>
    /// Checks a pasted personal access token with the host and holds it, with the accounts it reaches, for the person
    /// to choose from. The token is never logged, and a failure's sentence never repeats it.
    /// </summary>
    public async Task<GitTokenLook> CheckToken(Guid spaceId, Guid userId, string hostKind, string? token, CancellationToken cancellationToken)
    {
        Sweep();

        if (hosts.FirstOrDefault(host => host.Kind == hostKind) is not { AcceptsTokens: true } host)
        {
            return TokenRefused("That Git host does not accept personal access tokens.");
        }

        token = token?.Trim();

        if (GitRules.TokenProblem(token) is { } invalid)
        {
            return TokenRefused(invalid);
        }

        IReadOnlyList<GitHostAccount> accounts;

        try
        {
            accounts = await host.ListTokenAccounts(token!, cancellationToken);
        }
        catch (GitHostException failure)
        {
            logger.LogInformation("A {Host} token could not be checked: {Failure}", host.Kind, failure.Failure);
            return TokenRefused(failure.Message);
        }

        foreach (var earlier in attempts.Where(pair => pair.Value.SpaceId == spaceId && pair.Value.UserId == userId && pair.Value.Host.Kind == hostKind))
        {
            attempts.TryRemove(earlier.Key, out _);
        }

        var attempt = new Attempt(spaceId, userId, host, string.Empty)
        {
            Token = token,
            Accounts = accounts,
            ExpiresAt = time.GetUtcNow() + ChoiceLifetime,
        };
        attempt.End(GitSignInState.Done, null);
        var id = Guid.CreateVersion7();
        attempts[id] = attempt;
        return new GitTokenLook(id, accounts, null);
    }

    /// <summary>The token a finished token check holds, once the person has chosen an account from it; null for a device sign-in.</summary>
    public string? ChosenToken(Guid spaceId, Guid userId, Guid attemptId) =>
        Own(spaceId, userId, attemptId) is { State: GitSignInState.Done } attempt && time.GetUtcNow() < attempt.ExpiresAt
            ? attempt.Token
            : null;

    /// <summary>Where the attempt stands, asking the host first when the host's interval has passed.</summary>
    public async Task<GitSignInLook> Check(Guid spaceId, Guid userId, Guid attemptId, CancellationToken cancellationToken)
    {
        if (Own(spaceId, userId, attemptId) is not { } attempt)
        {
            return GitSignInLook.NotFound;
        }

        await attempt.Lock.WaitAsync(cancellationToken);

        try
        {
            await PollIfDue(attempt, cancellationToken);
            return attempt.Look();
        }
        finally
        {
            attempt.Lock.Release();
        }
    }

    /// <summary>An account a finished sign-in found, with its host, or null when there is no such choice now.</summary>
    public (IGitHost Host, GitHostAccount Account)? Choice(Guid spaceId, Guid userId, Guid attemptId, string accountId)
    {
        if (Own(spaceId, userId, attemptId) is not { State: GitSignInState.Done } attempt || time.GetUtcNow() >= attempt.ExpiresAt)
        {
            return null;
        }

        return attempt.Accounts.FirstOrDefault(account => account.Id == accountId) is { } found ? (attempt.Host, found) : null;
    }

    #endregion

    #region Private Methods

    private Attempt? Own(Guid spaceId, Guid userId, Guid attemptId)
    {
        // A pasted token does not outlive its choice, whichever attempt is looked at next.
        ForgetExpiredTokens();
        return attempts.TryGetValue(attemptId, out var attempt) && attempt.SpaceId == spaceId && attempt.UserId == userId ? attempt : null;
    }

    private async Task PollIfDue(Attempt attempt, CancellationToken cancellationToken)
    {
        var now = time.GetUtcNow();

        if (attempt.State is not (GitSignInState.Waiting or GitSignInState.SlowDown))
        {
            return;
        }

        if (now >= attempt.ExpiresAt)
        {
            attempt.End(GitSignInState.Expired, "The code ran out before it was approved. Start again.");
            return;
        }

        if (now < attempt.NextPollAt)
        {
            return;
        }

        try
        {
            var poll = await attempt.Host.PollSignIn(attempt.DeviceCode, cancellationToken);
            Apply(attempt, poll, now);
        }
        catch (GitHostException failure) when (failure.Failure is GitHostFailure.Unavailable)
        {
            logger.LogInformation("A {Host} sign-in could not be checked just now; it is asked again later", attempt.Host.Kind);
            attempt.NextPollAt = now + attempt.Interval;
            attempt.Problem = failure.Message;
        }
        catch (GitHostException failure)
        {
            logger.LogInformation("A {Host} sign-in ended: {Failure}", attempt.Host.Kind, failure.Failure);
            attempt.End(GitSignInState.Refused, failure.Message);
        }
    }

    private static void Apply(Attempt attempt, GitSignInPoll poll, DateTimeOffset now)
    {
        attempt.Problem = null;

        switch (poll.State)
        {
            case GitSignInState.SlowDown:
                attempt.Interval += SlowDownStep;
                attempt.NextPollAt = now + attempt.Interval;
                break;
            case GitSignInState.Waiting:
                attempt.NextPollAt = now + attempt.Interval;
                break;
            case GitSignInState.Refused:
                attempt.End(GitSignInState.Refused, "The sign-in was declined at the host.");
                break;
            case GitSignInState.Expired:
                attempt.End(GitSignInState.Expired, "The code ran out before it was approved. Start again.");
                break;
            case GitSignInState.Done:
                attempt.Accounts = poll.Accounts;
                attempt.ExpiresAt = now + ChoiceLifetime;
                attempt.End(GitSignInState.Done, null);
                break;
        }
    }

    private void ForgetExpiredTokens()
    {
        var now = time.GetUtcNow();

        foreach (var attempt in attempts.Values.Where(attempt => attempt.Token is not null && now >= attempt.ExpiresAt))
        {
            attempt.Token = null;
        }
    }

    private void Sweep()
    {
        var now = time.GetUtcNow();

        foreach (var ended in attempts.Where(pair => now >= pair.Value.ExpiresAt))
        {
            attempts.TryRemove(ended.Key, out _);
        }
    }

    private static GitTokenLook TokenRefused(string problem) => new(Guid.Empty, [], problem);

    private static GitSignInBegun Refused(string problem) => new(Guid.Empty, null, null, DateTimeOffset.MinValue, TimeSpan.Zero, problem);

    #endregion

    #region Nested Types

    private sealed class Attempt(Guid spaceId, Guid userId, IGitHost host, string deviceCode)
    {
        #region Properties

        public Guid SpaceId => spaceId;

        public Guid UserId => userId;

        public IGitHost Host => host;

        /// <summary>Cleared once the attempt ends, so a finished attempt holds nothing the host would accept.</summary>
        public string DeviceCode { get; private set; } = deviceCode;

        public SemaphoreSlim Lock { get; } = new(1, 1);

        public GitSignInState State { get; private set; } = GitSignInState.Waiting;

        public TimeSpan Interval { get; set; }

        public DateTimeOffset NextPollAt { get; set; }

        public DateTimeOffset ExpiresAt { get; set; }

        public IReadOnlyList<GitHostAccount> Accounts { get; set; } = [];

        public string? Problem { get; set; }

        /// <summary>A pasted personal access token, held until the attempt ends; null for a device sign-in.</summary>
        public string? Token { get; set; }

        #endregion

        #region Public Methods

        public void End(GitSignInState state, string? problem)
        {
            State = state;
            Problem = problem;
            DeviceCode = string.Empty;
        }

        public GitSignInLook Look() =>
            new(State is GitSignInState.SlowDown ? GitSignInState.Waiting : State, host.Kind, Accounts, Problem);

        #endregion
    }

    #endregion
}
