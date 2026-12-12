namespace Drover.Tests.Common;

/// <summary>How the fake provider answers the next refresh.</summary>
public enum FakeRefreshAnswer
{
    Renewed,
    Ended,
    ServerError,
    Unreachable,
}


/// <summary>One request that reached the fake provider's token address.</summary>
public sealed record FakeTokenRequest(string Grant, string? Code, string? Verifier, string? RefreshToken);


/// <summary>
/// A model provider's sign-in, played in memory: an authorization server that takes a PKCE challenge, hands out a
/// one-time code when the person approves, exchanges it for a token set, and rotates refresh tokens, refusing one
/// that was already spent. It stands for the provider, outside any Drover process, and records every request made
/// to its token address. Every token it makes is random, so a test can look for it where it must never appear.
/// </summary>
public sealed class FakeModelSignIn(
    string kind = FakeModelSignIn.PlanKind,
    bool isPersonalPlan = true,
    TimeProvider? time = null) : IModelSignIn
{
    #region Private Fields

    /// <summary>A kind that signs in with a person's own paid plan.</summary>
    public const string PlanKind = "test_plan_signin";

    /// <summary>A kind whose flow the provider offers to any app.</summary>
    public const string OpenKind = "test_open_signin";

    public const string AccountLabel = "sam@example.test";

    private readonly ConcurrentDictionary<string, string> challengesByState = new(StringComparer.Ordinal);

    private readonly ConcurrentDictionary<string, string> challengesByCode = new(StringComparer.Ordinal);

    private readonly ConcurrentDictionary<string, bool> spent = new(StringComparer.Ordinal);

    private readonly ConcurrentQueue<FakeTokenRequest> received = new();

    private readonly ConcurrentQueue<string> issued = new();

    private readonly ConcurrentQueue<string> revoked = new();

    private readonly TimeProvider clock = time ?? TimeProvider.System;

    private readonly ConcurrentQueue<IReadOnlyDictionary<string, string>> earliers = new();

    private readonly ConcurrentQueue<IReadOnlyDictionary<string, string>> replaced = new();

    private readonly ConcurrentQueue<DateTimeOffset> polls = new();

    /// <summary>The code the person enters on <see cref="DevicePage"/>.</summary>
    public const string DeviceCode = "ABCD-EFGH";

    #endregion

    #region Properties

    public static Uri AuthorizeAddress { get; } = new("https://auth.example.test/authorize");

    public static Uri RedirectUri { get; } = new("http://127.0.0.1:1455/auth/callback");

    /// <summary>Where the person enters the code of a sign-in the server polls for.</summary>
    public static Uri DevicePage { get; } = new("https://auth.example.test/device");

    public string Kind => kind;

    public string DisplayName => kind == PlanKind ? "Test plan" : "Test account";

    public bool IsPersonalPlan => isPersonalPlan;

    /// <summary>True when the provider's page may send the browser back to the server's own address.</summary>
    public bool CanReturnToServer { get; set; }

    /// <summary>How the next refreshes are answered.</summary>
    public FakeRefreshAnswer RefreshAnswer { get; set; } = FakeRefreshAnswer.Renewed;

    /// <summary>When true the token set has no end and no refresh token, as a key the provider made does.</summary>
    public bool NoEnd { get; set; }

    /// <summary>How long an access token lasts.</summary>
    public TimeSpan Lifetime { get; set; } = TimeSpan.FromHours(1);

    /// <summary>When set, a refresh waits for it before it answers, so a test can hold two callers at the same moment.</summary>
    public TaskCompletionSource? RefreshGate { get; set; }

    /// <summary>When set, finishing a pasted code waits for it, so a test can act while the exchange is under way.</summary>
    public TaskCompletionSource? FinishGate { get; set; }

    /// <summary>Completes when a pasted code reaches <see cref="Finish"/>.</summary>
    public TaskCompletionSource Finishing { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

    /// <summary>Called each time the provider has handed out a new token set, before the caller has it: a test can cancel the call there.</summary>
    public Action? AfterTokens { get; set; }

    public IReadOnlyList<FakeTokenRequest> Received => [.. received];

    public int Refreshes => received.Count(request => request.Grant == "refresh_token");

    public int Begins { get; private set; }

    /// <summary>What each attempt was handed of the person's earlier sign-in, in the order the attempts began.</summary>
    public IReadOnlyList<IReadOnlyDictionary<string, string>> Earliers => [.. earliers];

    /// <summary>What each attempt was told of the waiting attempt it ended, in the order they began.</summary>
    public IReadOnlyList<IReadOnlyDictionary<string, string>> Replaced => [.. replaced];

    /// <summary>When set, an approval is refused with this sentence, as a provider that signed the person in but allowed too little.</summary>
    public string? RefusalSentence { get; set; }

    /// <summary>When true, a refusal with <see cref="RefusalSentence"/> keeps what the provider registered, as a sign-in that did not allow plan use.</summary>
    public bool RefusalKeeps { get; set; }

    /// <summary>When true, a refusal with <see cref="RefusalSentence"/> ends the attempt, as a provider whose side of it is over.</summary>
    public bool RefusalEnds { get; set; }

    /// <summary>How a device that cannot listen signs in: by a code the server polls for, by a pasted code, or (null) not at all.</summary>
    public ModelSignInWait? CodeWait { get; set; }

    /// <summary>The provider's interval between polls, for <see cref="ModelSignInWait.Poll"/>.</summary>
    public TimeSpan PollInterval { get; set; } = TimeSpan.FromSeconds(5);

    /// <summary>Lets a test hold the provider's poll answer while the caller cancels.</summary>
    public Func<CancellationToken, Task>? BeforePollAnswer { get; set; }

    /// <summary>How long the provider's code lasts, for <see cref="ModelSignInWait.Poll"/>.</summary>
    public TimeSpan CodeLifetime { get; set; } = TimeSpan.FromMinutes(15);

    /// <summary>True once the person has entered the code and approved on the provider's page.</summary>
    public bool DeviceApproved { get; set; }

    /// <summary>True once the person has refused on the provider's page.</summary>
    public bool DeviceRefused { get; set; }

    /// <summary>When true, the next poll is told to slow down.</summary>
    public bool SlowDownOnce { get; set; }

    /// <summary>When true, the next poll cannot reach the provider.</summary>
    public bool UnreachableOnce { get; set; }

    /// <summary>When true, revocation reaches the provider and fails there.</summary>
    public bool RevokeFails { get; set; }

    /// <summary>When true, the revocation request reaches an HTTP timeout.</summary>
    public bool RevokeTimesOut { get; set; }

    /// <summary>Called once the revocation request starts; a test can cancel its caller here.</summary>
    public Action? BeforeRevoke { get; set; }

    /// <summary>When each poll reached the provider.</summary>
    public IReadOnlyList<DateTimeOffset> Polls => [.. polls];

    /// <summary>Every access and refresh token this provider has handed out.</summary>
    public IReadOnlyList<string> Issued => [.. issued];

    /// <summary>The access tokens of the sign-ins the provider was told are over.</summary>
    public IReadOnlyList<string> Revoked => [.. revoked];

    #endregion

    #region Public Methods

    /// <summary>What the person's device receives once they approve on the provider's page.</summary>
    public ModelSignInReturn Approve(string state)
    {
        var code = $"code-{Guid.NewGuid():N}";
        challengesByCode[code] = challengesByState.GetValueOrDefault(state) ?? string.Empty;
        return new ModelSignInReturn($"code={code}&state={Uri.EscapeDataString(state)}");
    }

    /// <summary>What the person's device receives when they refuse.</summary>
    public static ModelSignInReturn Refuse(string state) => new($"error=access_denied&state={Uri.EscapeDataString(state)}");

    /// <summary>The state an address from <see cref="Begin"/> carries.</summary>
    public static string StateOf(Uri address) => Read(address.Query)["state"];

    #endregion

    #region Interface Implementations

    public bool AcceptsRedirect(Uri? redirectUri) =>
        redirectUri is null
            ? CodeWait is not null
            : redirectUri.Scheme == RedirectUri.Scheme
        && redirectUri.Host == RedirectUri.Host
        && redirectUri.AbsolutePath == RedirectUri.AbsolutePath
        && redirectUri.Query.Length == 0;

    public Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        Begins++;
        earliers.Enqueue(attempt.Earlier);
        replaced.Enqueue(attempt.Replaced);
        var challenge = System.Buffers.Text.Base64Url.EncodeToString(SHA256.HashData(Encoding.ASCII.GetBytes(attempt.Verifier)));
        challengesByState[attempt.State] = challenge;
        var address = new UriBuilder(AuthorizeAddress)
        {
            Query = $"response_type=code&code_challenge={challenge}&code_challenge_method=S256&state={Uri.EscapeDataString(attempt.State)}&redirect_uri={Uri.EscapeDataString(attempt.RedirectUri?.AbsoluteUri ?? string.Empty)}",
        }.Uri;

        return Task.FromResult(attempt.RedirectUri is not null ? new ModelSignInStep(address, null, ModelSignInWait.Return) : CodeWait switch
        {
            ModelSignInWait.Poll => new ModelSignInStep(DevicePage, DeviceCode, ModelSignInWait.Poll)
            {
                Interval = PollInterval,
                Lifetime = CodeLifetime,
                Kept = new Dictionary<string, string> { ["device"] = $"device-{Guid.NewGuid():N}" },
            },
            ModelSignInWait.Paste => new ModelSignInStep(address, null, ModelSignInWait.Paste),
            _ => throw new ModelSignInRefusedException(),
        });
    }

    public async Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation)
    {
        if (attempt.Begun.ContainsKey("device"))
        {
            return await Poll(cancellation);
        }

        Finishing.TrySetResult();

        if (FinishGate is { } gate)
        {
            await gate.Task.WaitAsync(cancellation);
        }

        var answer = Read(arrived.Text);

        if (answer.ContainsKey("error") || answer.GetValueOrDefault("state") != attempt.State || answer.GetValueOrDefault("code") is not { } code)
        {
            throw new ModelSignInRefusedException();
        }

        if (RefusalSentence is { } sentence)
        {
            throw new ModelSignInRefusedException(sentence)
            {
                Kept = RefusalKeeps ? new Dictionary<string, string> { ["client"] = $"fake-client-{Guid.NewGuid():N}" } : [],
                EndsAttempt = RefusalEnds,
            };
        }

        received.Enqueue(new FakeTokenRequest("authorization_code", code, attempt.Verifier, null));
        var expected = System.Buffers.Text.Base64Url.EncodeToString(SHA256.HashData(Encoding.ASCII.GetBytes(attempt.Verifier)));

        if (!challengesByCode.TryRemove(code, out var challenge) || challenge != expected)
        {
            throw new ModelSignInRefusedException();
        }

        // What a provider keeps for a later sign-in, such as a client id it issued to the person.
        return NewTokens() with { Details = new Dictionary<string, string> { ["client"] = $"fake-client-{Guid.NewGuid():N}" } };
    }

    public async Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation)
    {
        received.Enqueue(new FakeTokenRequest("refresh_token", null, null, current.RefreshToken));

        if (RefreshGate is { } gate)
        {
            await gate.Task.WaitAsync(cancellation);
        }

        return RefreshAnswer switch
        {
            FakeRefreshAnswer.Ended => throw new SignInEndedException(),
            FakeRefreshAnswer.ServerError => throw ModelProviderException.FromStatus(503),
            FakeRefreshAnswer.Unreachable => throw ModelProviderException.FromNetwork(),
            _ when current.RefreshToken is null || !spent.TryAdd(current.RefreshToken, true) => throw new SignInEndedException(),
            _ => NewTokens() with { Details = current.Details },
        };
    }

    public Task Revoke(ModelTokens current, CancellationToken cancellation)
    {
        revoked.Enqueue(current.AccessToken);
        BeforeRevoke?.Invoke();
        cancellation.ThrowIfCancellationRequested();

        if (RevokeTimesOut)
        {
            return Task.FromException(new TaskCanceledException("The provider revocation timed out."));
        }

        return RevokeFails
            ? Task.FromException(ModelProviderException.FromStatus((int)HttpStatusCode.BadGateway))
            : Task.CompletedTask;
    }

    #endregion

    #region Private Methods

    /// <summary>One poll of the provider's device flow.</summary>
    private async Task<ModelTokens?> Poll(CancellationToken cancellation)
    {
        polls.Enqueue(clock.GetUtcNow());

        if (BeforePollAnswer is { } wait)
        {
            await wait(cancellation);
        }

        if (SlowDownOnce)
        {
            SlowDownOnce = false;
            throw new ModelSignInSlowDownException();
        }

        if (UnreachableOnce)
        {
            UnreachableOnce = false;
            throw ModelProviderException.FromNetwork();
        }

        if (DeviceRefused)
        {
            throw new ModelSignInRefusedException();
        }

        if (!DeviceApproved)
        {
            return null;
        }

        received.Enqueue(new FakeTokenRequest("device_code", null, null, null));
        return NewTokens() with { Details = new Dictionary<string, string> { ["flow"] = "code" } };
    }

    private ModelTokens NewTokens()
    {
        var tokens = new ModelTokens
        {
            AccessToken = $"fake-access-{Guid.NewGuid():N}",
            RefreshToken = $"fake-refresh-{Guid.NewGuid():N}",
            ExpiresAt = NoEnd ? null : clock.GetUtcNow() + Lifetime,
            Scopes = ["models"],
            AccountLabel = AccountLabel,
        };
        issued.Enqueue(tokens.AccessToken);
        issued.Enqueue(tokens.RefreshToken);
        AfterTokens?.Invoke();
        return tokens;
    }

    private static Dictionary<string, string> Read(string query) =>
        query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries)
            .Select(pair => pair.Split('=', 2))
            .ToDictionary(pair => Uri.UnescapeDataString(pair[0]), pair => pair.Length > 1 ? Uri.UnescapeDataString(pair[1]) : string.Empty, StringComparer.Ordinal);

    #endregion
}
