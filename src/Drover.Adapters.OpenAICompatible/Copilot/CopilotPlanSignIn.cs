namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Signs a person in to their own Copilot plan with the bundled public GitHub Copilot client. The GitHub user
/// credential remains private in the vault and is exchanged for a short-lived Copilot token, which is the credential
/// sent by a model call. Every client uses GitHub's device-code flow; a listener is ignored when a device has one.
/// </summary>
public sealed class CopilotPlanSignIn(
    IHttpClientFactory httpClients,
    IOptionsMonitor<CopilotPlanOptions> options,
    TimeProvider time) : IModelSignIn
{
    #region Private Fields

    public const string HttpClientName = "drover-copilot-signin";

    private const string DeviceGrant = "urn:ietf:params:oauth:grant-type:device_code";

    private const string DeviceCodeKey = "device_code";

    internal const string ApiAddressDetail = "copilot_api_address";

    private const int MaxAnswerBytes = 64 * 1024;

    #endregion

    #region Properties

    public string Kind => ModelConnectionKinds.CopilotSignIn;

    public string DisplayName => "GitHub Copilot";

    public bool IsPersonalPlan => true;

    #endregion

    #region Interface Implementations

    /// <summary>
    /// No browser return is needed. A loopback listener a device offers is accepted but not used.
    /// </summary>
    public bool AcceptsRedirect(Uri? redirectUri)
    {
        return redirectUri is null
            || redirectUri.IsAbsoluteUri
            && redirectUri.Scheme == Uri.UriSchemeHttp
            && IsLoopback(redirectUri)
            && redirectUri.Query.Length == 0
            && redirectUri.Fragment.Length == 0
            && redirectUri.UserInfo.Length == 0;
    }

    public Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        Settings();
        return BeginDevice(cancellation);
    }

    public Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation) =>
        FinishDevice(attempt, cancellation);

    public async Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation)
    {
        var github = current.RenewalAccessToken is { Length: > 0 } renewal
            ? current with
            {
                AccessToken = renewal,
                ExpiresAt = current.RenewalExpiresAt,
                RenewalAccessToken = null,
                RenewalExpiresAt = null,
            }
            : current;

        // The Copilot bearer and GitHub grant have independent lifetimes. Rotating the latter
        // invalidates the previous refresh token even if the subsequent exchange fails.
        if (github.ExpiresAt > time.GetUtcNow().AddMinutes(1))
        {
            return await Exchange(github, cancellation);
        }

        if (github.RefreshToken is { Length: > 0 } refreshToken)
        {
            var body = TokenBody(new Dictionary<string, string>
            {
                ["grant_type"] = "refresh_token",
                ["refresh_token"] = refreshToken,
            });
            github = await RefreshGitHub(body, github, cancellation);
        }
        else if (github.ExpiresAt is { } expiresAt && expiresAt <= time.GetUtcNow())
        {
            throw new SignInEndedException();
        }

        return await Exchange(github, cancellation);
    }

    /// <summary>
    /// A public OAuth client cannot authenticate grant revocation. Drover signs out locally; the person can remove
    /// the device authorization from GitHub's own application settings.
    /// </summary>
    public Task Revoke(ModelTokens current, CancellationToken cancellation) => Task.CompletedTask;

    #endregion

    #region Starting

    private async Task<ModelSignInStep> BeginDevice(CancellationToken cancellation)
    {
        var settings = Settings();
        EnsureAbsolute(settings.DeviceCodeAddress, nameof(CopilotPlanOptions.DeviceCodeAddress));
        using var request = Form(
            settings.DeviceCodeAddress,
            new Dictionary<string, string>
            {
                ["client_id"] = CopilotPlanOptions.ClientId,
                ["scope"] = settings.Scope,
            });
        using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);

        if (!response.IsSuccessStatusCode)
        {
            throw ModelProviderException.FromStatus((int)response.StatusCode);
        }

        using var document = await ReadAnswer(response, cancellation);
        var root = document.RootElement;
        var deviceCode = Text(root, DeviceCodeKey);
        var userCode = Text(root, "user_code");
        var verification = Text(root, "verification_uri");
        var expiresIn = Number(root, "expires_in");
        var interval = root.TryGetProperty("interval", out var intervalElement) && intervalElement.TryGetInt32(out var seconds)
            ? TimeSpan.FromSeconds(Math.Max(seconds, 1))
            : TimeSpan.FromSeconds(5);

        if (deviceCode is null || userCode is null || verification is null || expiresIn is null)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        if (!Uri.TryCreate(verification, UriKind.Absolute, out var address)
            || address.Scheme is not ("https" or "http"))
        {
            throw ModelProviderException.FromRefusal("The provider returned a verification address that is not a web address.");
        }

        var lifetime = TimeSpan.FromSeconds(Math.Min(expiresIn.Value, (int)TimeSpan.FromMinutes(15).TotalSeconds));
        return new ModelSignInStep(address, userCode, ModelSignInWait.Poll)
        {
            Interval = interval,
            Lifetime = lifetime,
            Kept = new Dictionary<string, string>(StringComparer.Ordinal) { [DeviceCodeKey] = deviceCode },
        };
    }

    #endregion

    #region Finishing

    private async Task<ModelTokens?> FinishDevice(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        if (attempt.Begun.TryGetValue(DeviceCodeKey, out var deviceCode) is false || deviceCode.Length == 0)
        {
            throw new ModelSignInRefusedException();
        }

        var settings = Settings();
        var body = TokenBody(new Dictionary<string, string>
        {
            ["grant_type"] = DeviceGrant,
            [DeviceCodeKey] = deviceCode,
        });
        EnsureAbsolute(settings.TokenAddress, nameof(CopilotPlanOptions.TokenAddress));
        using var request = Form(settings.TokenAddress, body);
        using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
        using var document = await ReadAnswer(response, cancellation);
        var root = document.RootElement;

        if (Text(root, "access_token") is { Length: > 0 })
        {
            return await Complete(await WithAccount(ToGitHubTokens(root, null), cancellation), cancellation);
        }

        var error = Text(root, "error");

        if (error is "authorization_pending")
        {
            return null;
        }

        if (error is "slow_down")
        {
            throw SlowDown(root);
        }

        if (error is "access_denied" or "expired_token")
        {
            throw new ModelSignInRefusedException();
        }

        throw response.IsSuccessStatusCode
            ? ModelProviderException.FromMalformedResponse()
            : ModelProviderException.FromStatus((int)response.StatusCode);
    }

    #endregion

    #region Token Requests

    private async Task<ModelTokens> RefreshGitHub(
        Dictionary<string, string> body,
        ModelTokens current,
        CancellationToken cancellation)
    {
        var address = Settings().TokenAddress;
        EnsureAbsolute(address, nameof(CopilotPlanOptions.TokenAddress));
        using var request = Form(address, body);

        try
        {
            using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
            if (!response.IsSuccessStatusCode)
            {
                throw await RenewalFailure(response, cancellation);
            }

            using var document = await ReadAnswer(response, cancellation);
            return ToGitHubTokens(document.RootElement, current);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (exception is HttpRequestException or IOException or TaskCanceledException { InnerException: TimeoutException })
        {
            throw ModelProviderException.FromNetwork();
        }
    }

    private async Task<Exception> RenewalFailure(HttpResponseMessage response, CancellationToken cancellation)
    {
        var status = (int)response.StatusCode;
        var headers = response.Headers;
        var exhausted = headers.TryGetValues("X-RateLimit-Remaining", out var remaining)
            && remaining.Contains("0");
        if (status is 429 || status is 403 && (exhausted || headers.RetryAfter is not null))
        {
            var now = time.GetUtcNow();
            var delay = ProtocolFailureMapping.ParseRetryAfter(headers.RetryAfter?.ToString(), now);
            if (exhausted && headers.TryGetValues("X-RateLimit-Reset", out var reset)
                && long.TryParse(reset.FirstOrDefault(), out var seconds)
                && seconds > now.ToUnixTimeSeconds() && seconds <= DateTimeOffset.MaxValue.ToUnixTimeSeconds())
            {
                var untilReset = DateTimeOffset.FromUnixTimeSeconds(seconds) - now;
                if (delay is null || untilReset > delay)
                {
                    delay = untilReset;
                }
            }

            var limited = ModelProviderException.FromStatus(429, delay ?? TimeSpan.FromMinutes(1));
            return new ModelProviderException(limited.Failure, limited.Message, limited.RetryAfter) { HttpStatus = status };
        }

        if (status is 401 or 403)
        {
            return new SignInEndedException();
        }

        if (status is 400 && await ErrorCode(response, cancellation) is { } code
            && (code is "invalid_grant" or "bad_refresh_token" || code.StartsWith("refresh_token_", StringComparison.Ordinal)))
        {
            return new SignInEndedException();
        }

        return ModelProviderException.FromStatus(status);
    }

    private static async Task<string?> ErrorCode(HttpResponseMessage response, CancellationToken cancellation)
    {
        try
        {
            using var document = await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "sign-in answer", cancellation);
            return Text(document.RootElement, "error");
        }
#pragma warning disable DRV0005
        catch (Exception exception) when (exception is JsonException or ModelProviderException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    private ModelTokens ToGitHubTokens(JsonElement answer, ModelTokens? current)
    {
        if (answer.ValueKind is not JsonValueKind.Object || Text(answer, "access_token") is not { Length: > 0 } accessToken)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var expiresIn = answer.TryGetProperty("expires_in", out var seconds) && seconds.ValueKind is JsonValueKind.Number
            && seconds.TryGetInt64(out var value) && value > 0
            ? TimeSpan.FromSeconds(value)
            : (TimeSpan?)null;
        var scopes = Text(answer, "scope") is { Length: > 0 } granted
            ? granted.Split(' ', StringSplitOptions.RemoveEmptyEntries)
            : current?.Scopes ?? Settings().Scope.Split(' ', StringSplitOptions.RemoveEmptyEntries);

        return new ModelTokens
        {
            AccessToken = accessToken,
            RefreshToken = Text(answer, "refresh_token") ?? current?.RefreshToken,
            ExpiresAt = expiresIn is { } lifetime ? time.GetUtcNow() + lifetime : null,
            Scopes = scopes,
            AccountLabel = current?.AccountLabel,
            Details = current?.Details ?? new Dictionary<string, string>(StringComparer.Ordinal),
        };
    }

    private async Task<ModelTokens> Complete(ModelTokens github, CancellationToken cancellation) =>
        await Exchange(github with { Details = new Dictionary<string, string>(StringComparer.Ordinal) }, cancellation);

    private async Task<ModelTokens> Exchange(ModelTokens github, CancellationToken cancellation)
    {
        var address = Settings().CopilotTokenAddress;
        EnsureAbsolute(address, nameof(CopilotPlanOptions.CopilotTokenAddress));
        using var request = new HttpRequestMessage(HttpMethod.Get, address);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", github.AccessToken);
        ApplyCopilotHeaders(request);

        try
        {
            using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
            if (!response.IsSuccessStatusCode)
            {
                throw await RenewalFailure(response, cancellation);
            }

            using var document = await ReadAnswer(response, cancellation);
            return ToCopilotTokens(document.RootElement, github);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (exception is HttpRequestException or IOException or TaskCanceledException { InnerException: TimeoutException })
        {
            throw ModelProviderException.FromNetwork();
        }
    }

    private ModelTokens ToCopilotTokens(JsonElement answer, ModelTokens github)
    {
        if (answer.ValueKind is not JsonValueKind.Object || Text(answer, "token") is not { Length: > 0 } token)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var endpoint = AccountEndpoint(answer);
        var expiresAt = ExpiresAt(answer);

        return new ModelTokens
        {
            AccessToken = token,
            RefreshToken = github.RefreshToken,
            ExpiresAt = expiresAt,
            RenewalAccessToken = github.AccessToken,
            RenewalExpiresAt = github.ExpiresAt,
            Scopes = github.Scopes,
            AccountLabel = github.AccountLabel,
            Details = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                [ApiAddressDetail] = endpoint.AbsoluteUri,
            },
        };
    }

    private Uri AccountEndpoint(JsonElement answer)
    {
        if (answer.TryGetProperty("endpoints", out var endpoints)
            && endpoints.ValueKind is JsonValueKind.Object
            && Text(endpoints, "api") is { Length: > 0 } published)
        {
            return HttpsAddress(published);
        }

        var proxy = answer.TryGetProperty("endpoints", out endpoints) && endpoints.ValueKind is JsonValueKind.Object
            ? Text(endpoints, "proxy")
            : null;
        proxy ??= Text(answer, "proxy-ep");

        if (proxy is not { Length: > 0 })
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var address = HttpsAddress(proxy);
        var builder = new UriBuilder(address);
        builder.Host = address.Host.StartsWith("proxy.", StringComparison.OrdinalIgnoreCase)
            ? $"api.{address.Host[6..]}"
            : address.Host.StartsWith("proxy-", StringComparison.OrdinalIgnoreCase)
                ? $"api-{address.Host[6..]}"
                : throw ModelProviderException.FromMalformedResponse();
        return CopilotApiAddress.WithTrailingSlash(builder.Uri);
    }

    private static DateTimeOffset ExpiresAt(JsonElement answer)
    {
        if (answer.TryGetProperty("expires_at", out var expires)
            && expires.ValueKind is JsonValueKind.Number
            && expires.TryGetInt64(out var seconds)
            && seconds > 0)
        {
            return DateTimeOffset.FromUnixTimeSeconds(seconds);
        }

        throw ModelProviderException.FromMalformedResponse();
    }

    private static Uri HttpsAddress(string value)
    {
        if (!Uri.TryCreate(value, UriKind.Absolute, out var address)
            || address.Scheme != Uri.UriSchemeHttps
            || address.UserInfo.Length > 0)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        return CopilotApiAddress.WithTrailingSlash(address);
    }

    private async Task<ModelTokens> WithAccount(ModelTokens tokens, CancellationToken cancellation)
    {
        var label = await ReadAccountLabel(tokens.AccessToken, cancellation);
        return label is null ? tokens : tokens with { AccountLabel = label };
    }

    private async Task<string?> ReadAccountLabel(string accessToken, CancellationToken cancellation)
    {
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, Settings().UserAddress);
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", accessToken);
            ApplyGitHubHeaders(request);
            using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);

            if (!response.IsSuccessStatusCode)
            {
                return null;
            }

            using var document = await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "account", cancellation);
            return Text(document.RootElement, "login");
        }
        // The account name is a label only: a missing or malformed answer still leaves a usable token set.
#pragma warning disable DRV0005
        catch (Exception exception) when (exception is HttpRequestException or JsonException or IOException or ModelProviderException
            || (exception is TaskCanceledException && !cancellation.IsCancellationRequested))
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Requests

    private HttpClient Auth() => httpClients.CreateClient(HttpClientName);

    private static HttpRequestMessage Form(Uri address, Dictionary<string, string> body)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, address) { Content = new FormUrlEncodedContent(body) };
        ApplyGitHubHeaders(request);
        return request;
    }

    private static void ApplyGitHubHeaders(HttpRequestMessage request)
    {
        request.Headers.Accept.Clear();
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        request.Headers.UserAgent.Clear();
        request.Headers.UserAgent.ParseAdd(CopilotPlanOptions.UserAgent);
    }

    private static void ApplyCopilotHeaders(HttpRequestMessage request)
    {
        ApplyGitHubHeaders(request);
        CopilotRequestHeaders.Apply(request);
    }

    private static Dictionary<string, string> TokenBody(Dictionary<string, string> fields)
    {
        fields["client_id"] = CopilotPlanOptions.ClientId;
        return fields;
    }

    private static async Task<JsonDocument> ReadAnswer(HttpResponseMessage response, CancellationToken cancellation) =>
        await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "sign-in answer", cancellation);

    private static void EnsureAbsolute(Uri address, string name)
    {
        if (!address.IsAbsoluteUri)
        {
            throw ModelProviderException.FromRefusal(
                $"The server setting {CopilotPlanOptions.Section}:{name} is not a whole address. Ask the operator to correct it.");
        }
    }

    private static ModelSignInSlowDownException SlowDown(JsonElement root)
    {
        var interval = root.TryGetProperty("interval", out var named) && named.TryGetInt32(out var seconds) && seconds > 0
            ? TimeSpan.FromSeconds(seconds)
            : (TimeSpan?)null;
        return new ModelSignInSlowDownException(interval);
    }

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String ? value.GetString() : null;

    private static int? Number(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.TryGetInt32(out var number) ? number : null;

    #endregion

    #region Returns

    private CopilotPlanOptions Settings() => CopilotPlanOptions.Validated(options.CurrentValue);

    private static bool IsLoopback(Uri address) =>
        address.IsLoopback || string.Equals(address.Host, "localhost", StringComparison.OrdinalIgnoreCase);

    #endregion

}
