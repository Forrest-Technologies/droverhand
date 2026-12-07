namespace Drover.Adapters.Tests.Support;

/// <summary>
/// The xAI device-code server, played in memory. It answers a code, waits until the test approves, then issues a
/// token set and rotates refresh tokens. Pending polls and refusals are not recorded, so the poll suite sees an
/// empty exchange list until a token set exists. Every token it makes is random, made here; none is real.
/// </summary>
public sealed class XaiPlanAuthServer : HttpMessageHandler
{
    #region Private Fields

    private readonly ConcurrentDictionary<string, bool> refreshTokens = new(StringComparer.Ordinal);

    private readonly ConcurrentQueue<SentForm> sent = new();

    private readonly ConcurrentQueue<SignInTokenRequest> tokenRequests = new();

    private string? deviceCode;

    #endregion

    #region Properties

    public ChangingOptions<XaiPlanOptions> Options { get; } = new(new XaiPlanOptions());

    public SignInServerAnswer RefreshAnswer { get; set; } = SignInServerAnswer.Renewed;

    public string EndedCode { get; set; } = "invalid_grant";

    public DeviceAnswer Device { get; set; } = DeviceAnswer.Pending;

    public string RefusedCode { get; set; } = "access_denied";

    public string? VerificationUriComplete { get; set; } = "https://auth.x.ai/device?user_code=made-up";

    public string? VerificationUri { get; set; } = "https://auth.x.ai/device";

    public int StartExpiresIn { get; set; } = 600;

    public int? StartInterval { get; set; } = 5;

    public int? SlowDownInterval { get; set; }

    /// <summary>When set, the next refresh is this status with <see cref="RefreshError"/>, and the sign-in is not over unless that error says so.</summary>
    public HttpStatusCode? RefreshStatus { get; set; }

    public string RefreshError { get; set; } = "unauthorized";

    public bool OmitRefreshToken { get; set; }

    public bool OmitExpiresIn { get; set; }

    public IReadOnlyList<SentForm> Sent => [.. sent];

    public IReadOnlyList<SignInTokenRequest> TokenRequests => [.. tokenRequests];

    #endregion

    #region Public Methods

    public XaiPlanSignIn SignIn(TimeProvider? clock = null) =>
        new(new FixtureHttpClientFactory(this), Options, clock ?? TimeProvider.System);

    #endregion

    #region Interface Implementations

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var body = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellationToken);
        var form = Parse(body);
        var message = new SentForm(request.Method, request.RequestUri!, form);
        sent.Enqueue(message);
        var path = request.RequestUri?.AbsolutePath ?? string.Empty;

        if (path.EndsWith("/device/code", StringComparison.Ordinal))
        {
            return Start();
        }

        if (path.EndsWith("/token", StringComparison.Ordinal))
        {
            return Token(form);
        }

        return Json(HttpStatusCode.NotFound, "{}");
    }

    #endregion

    #region Private Methods

    private HttpResponseMessage Start()
    {
        deviceCode = $"device-{Guid.NewGuid():N}";
        var answer = new JsonObject
        {
            ["device_code"] = deviceCode,
            ["user_code"] = $"user-{Guid.NewGuid():N}"[..13],
            ["expires_in"] = StartExpiresIn,
        };

        if (VerificationUri is not null)
        {
            answer["verification_uri"] = VerificationUri;
        }

        if (VerificationUriComplete is not null)
        {
            answer["verification_uri_complete"] = VerificationUriComplete;
        }

        if (StartInterval is int interval)
        {
            answer["interval"] = interval;
        }

        return Json(HttpStatusCode.OK, answer.ToJsonString());
    }

    private HttpResponseMessage Token(Dictionary<string, string> form)
    {
        var grant = form.GetValueOrDefault("grant_type") ?? string.Empty;

        if (grant == "refresh_token")
        {
            tokenRequests.Enqueue(new SignInTokenRequest(grant, null, null, form.GetValueOrDefault("refresh_token")));
            return Refresh(form);
        }

        if (grant != "urn:ietf:params:oauth:grant-type:device_code")
        {
            return Json(HttpStatusCode.BadRequest, """{"error":"unsupported_grant_type"}""");
        }

        if (Device == DeviceAnswer.SlowDown)
        {
            Device = DeviceAnswer.Pending;
            var slow = new JsonObject { ["error"] = "slow_down" };

            if (SlowDownInterval is int seconds)
            {
                slow["interval"] = seconds;
            }

            return Json(HttpStatusCode.BadRequest, slow.ToJsonString());
        }

        if (Device == DeviceAnswer.Refused)
        {
            return Json(HttpStatusCode.BadRequest, new JsonObject { ["error"] = RefusedCode }.ToJsonString());
        }

        if (Device != DeviceAnswer.Approved || form.GetValueOrDefault("device_code") != deviceCode)
        {
            return Json(HttpStatusCode.BadRequest, """{"error":"authorization_pending"}""");
        }

        tokenRequests.Enqueue(new SignInTokenRequest(grant, form.GetValueOrDefault("device_code"), null, null));
        return Tokens();
    }

    private HttpResponseMessage Refresh(Dictionary<string, string> form)
    {
        if (RefreshStatus is { } status)
        {
            return Json(status, new JsonObject { ["error"] = RefreshError }.ToJsonString());
        }

        switch (RefreshAnswer)
        {
            case SignInServerAnswer.ServerError:
                return Json(HttpStatusCode.InternalServerError, "{}");
            case SignInServerAnswer.Unreachable:
                throw new HttpRequestException("unreachable");
            case SignInServerAnswer.Ended:
                return Json(HttpStatusCode.BadRequest, new JsonObject { ["error"] = EndedCode }.ToJsonString());
        }

        if (OmitRefreshToken)
        {
            return Tokens(rotate: false);
        }

        if (form.GetValueOrDefault("refresh_token") is not { } token || !refreshTokens.TryUpdate(token, true, false))
        {
            return Json(HttpStatusCode.BadRequest, """{"error":"invalid_grant"}""");
        }

        return Tokens();
    }

    private HttpResponseMessage Tokens(bool rotate = true)
    {
        var answer = new JsonObject
        {
            ["access_token"] = $"xai-{Guid.NewGuid():N}",
        };

        if (rotate && !OmitRefreshToken)
        {
            var refresh = $"refresh-{Guid.NewGuid():N}";
            refreshTokens[refresh] = false;
            answer["refresh_token"] = refresh;
        }

        if (!OmitExpiresIn)
        {
            answer["expires_in"] = 3600;
        }

        return Json(HttpStatusCode.OK, answer.ToJsonString());
    }

    private static HttpResponseMessage Json(HttpStatusCode status, string body) =>
        new(status) { Content = new StringContent(body, Encoding.UTF8, "application/json") };

    private static Dictionary<string, string> Parse(string text) =>
        text.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries)
            .Select(pair => pair.Split('=', 2))
            .ToDictionary(
                pair => Uri.UnescapeDataString(pair[0].Replace('+', ' ')),
                pair => pair.Length > 1 ? Uri.UnescapeDataString(pair[1].Replace('+', ' ')) : string.Empty,
                StringComparer.Ordinal);

    #endregion
}
