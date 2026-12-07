namespace Drover.Adapters.Tests.Support;

/// <summary>
/// Poe's sign-in page and key exchange, played in memory from what its documentation says
/// (https://creator.poe.com/docs/external-applications/sign-in-with-poe, read 2026-12-01): the exchange takes a
/// one-time code, the PKCE verifier and the same redirect, as a form, and answers a key. Every key it makes is
/// random, so a test can look for it where it must never appear.
/// </summary>
public sealed class FakePoe
{
    #region Private Fields

    private readonly ConcurrentDictionary<string, string> challengesByState = new(StringComparer.Ordinal);

    private readonly ConcurrentDictionary<string, string> challengesByCode = new(StringComparer.Ordinal);

    private readonly ConcurrentQueue<SentRequest> requests = new();

    private readonly ConcurrentQueue<Dictionary<string, string>> exchanges = new();

    #endregion

    #region Properties

    public HttpStatusCode ExchangeStatus { get; set; } = HttpStatusCode.OK;

    /// <summary>When set, the answer names this many seconds until the key ends. Null names no end.</summary>
    public int? ExpiresIn { get; set; }

    public bool Unreachable { get; set; }

    public IReadOnlyList<SentRequest> Requests => [.. requests];

    public IReadOnlyList<Dictionary<string, string>> Exchanges => [.. exchanges];

    #endregion

    #region Public Methods

    public void Opened(Uri address)
    {
        var query = Read(address.Query);
        challengesByState[query["state"]] = query["code_challenge"];
    }

    public string Approve(string state)
    {
        var code = $"code-{Guid.NewGuid():N}";
        challengesByCode[code] = challengesByState.GetValueOrDefault(state) ?? string.Empty;
        return $"code={code}&state={Uri.EscapeDataString(state)}";
    }

    public async Task<HttpResponseMessage> Answer(HttpRequestMessage request, CancellationToken cancellation)
    {
        var body = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellation);
        var form = Read(body);
        requests.Enqueue(new SentRequest(request.Method, request.RequestUri!, new Dictionary<string, string>(), body));
        exchanges.Enqueue(form);

        if (Unreachable)
        {
            throw new HttpRequestException("The network is down.");
        }

        if (ExchangeStatus != HttpStatusCode.OK)
        {
            return ScriptedHandler.Json(ExchangeStatus, """{"error":"invalid_grant"}""");
        }

        var code = form.GetValueOrDefault("code") ?? string.Empty;
        var verifier = form.GetValueOrDefault("code_verifier") ?? string.Empty;
        var challenge = Convert.ToBase64String(SHA256.HashData(Encoding.ASCII.GetBytes(verifier))).TrimEnd('=').Replace('+', '-').Replace('/', '_');

        if (!challengesByCode.TryRemove(code, out var expected) || expected != challenge)
        {
            return ScriptedHandler.Json(HttpStatusCode.Forbidden, """{"error":"invalid_grant"}""");
        }

        var key = $"poe-{Guid.NewGuid():N}";
        var expiry = ExpiresIn is int seconds ? seconds.ToString(System.Globalization.CultureInfo.InvariantCulture) : "null";
        return ScriptedHandler.Json(HttpStatusCode.OK, $$"""{"api_key":"{{key}}","api_key_expires_in":{{expiry}}}""");
    }

    public static Dictionary<string, string> Read(string query) =>
        query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries)
            .Select(pair => pair.Split('=', 2))
            .ToDictionary(
                pair => Uri.UnescapeDataString(pair[0].Replace('+', ' ')),
                pair => pair.Length > 1 ? Uri.UnescapeDataString(pair[1].Replace('+', ' ')) : string.Empty,
                StringComparer.Ordinal);

    #endregion
}


/// <summary>A Poe sign-in aimed at <see cref="FakePoe"/>, which learns each page's challenge as it is opened.</summary>
public sealed class PoeSignInRig
{
    #region Private Fields

    public const string TestClientId = "poe-test-client";

    #endregion

    #region Constructors

    public PoeSignInRig(PoeSignInOptions? settings = null, TimeProvider? clock = null)
    {
        Options = new ChangingOptions<PoeSignInOptions>(settings ?? new PoeSignInOptions { ClientId = TestClientId });
        Clock = clock ?? TimeProvider.System;
        var handler = new ScriptedHandler((request, _, cancellation) => Provider.Answer(request, cancellation));
        SignIn = new Opening(new PoeSignIn(new FixtureHttpClientFactory(handler), Options, Clock), Provider);
    }

    #endregion

    #region Properties

    public FakePoe Provider { get; } = new();

    public ChangingOptions<PoeSignInOptions> Options { get; }

    public TimeProvider Clock { get; }

    public IModelSignIn SignIn { get; }

    #endregion

    #region Nested Types

    private sealed class Opening(IModelSignIn inner, FakePoe provider) : IModelSignIn
    {
        #region Interface Implementations

        public string Kind => inner.Kind;

        public string DisplayName => inner.DisplayName;

        public bool IsPersonalPlan => inner.IsPersonalPlan;

        public bool CanReturnToServer => inner.CanReturnToServer;

        public bool AcceptsRedirect(Uri? redirectUri) => inner.AcceptsRedirect(redirectUri);

        public async Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
        {
            var step = await inner.Begin(attempt, cancellation);
            provider.Opened(step.Address);
            return step;
        }

        public Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation) =>
            inner.Finish(attempt, arrived, cancellation);

        public Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation) => inner.Refresh(current, cancellation);

        public Task Revoke(ModelTokens current, CancellationToken cancellation) => inner.Revoke(current, cancellation);

        #endregion
    }

    #endregion
}
