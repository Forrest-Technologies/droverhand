namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Signs a person in to their own Copilot plan with the operator's registered GitHub OAuth app. The GitHub user
/// credential remains private in the vault and is exchanged for a short-lived Copilot token, which is the credential
/// sent by a model call. A device that listens gets the browser's return with PKCE; a device that cannot listen uses
/// GitHub's device-code flow. See <see cref="CopilotPlanOptions"/> for the sources.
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
    /// A loopback address on the configured path and any port, or no address at all: such a device uses the device
    /// code. The address sent to GitHub names the configured host on the device's port.
    /// </summary>
    public bool AcceptsRedirect(Uri? redirectUri)
    {
        if (redirectUri is null)
        {
            return true;
        }

        var configured = options.CurrentValue.RedirectUri;

        return redirectUri.IsAbsoluteUri
            && redirectUri.Scheme == Uri.UriSchemeHttp
            && IsLoopback(redirectUri)
            && IsLoopback(configured)
            && redirectUri.AbsolutePath == configured.AbsolutePath
            && redirectUri.Query.Length == 0
            && redirectUri.Fragment.Length == 0
            && redirectUri.UserInfo.Length == 0;
    }

    public Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        EnsureClientId();
        EnsureClientSecret();
        return attempt.RedirectUri is null ? BeginDevice(cancellation) : Task.FromResult(BeginReturn(attempt));
    }

    public Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation) =>
        attempt.RedirectUri is null ? FinishDevice(attempt, cancellation) : FinishReturn(attempt, arrived, cancellation);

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

        if (github.RefreshToken is { Length: > 0 } refreshToken)
        {
            EnsureClientId();
            EnsureClientSecret();
            var settings = options.CurrentValue;
            var body = TokenBody(settings, new Dictionary<string, string>
            {
                ["grant_type"] = "refresh_token",
                ["refresh_token"] = refreshToken,
            });
            github = await AskGitHub(body, github, refreshing: true, cancellation);
        }

        return await Exchange(github, cancellation);
    }

    public async Task Revoke(ModelTokens current, CancellationToken cancellation)
    {
        var settings = options.CurrentValue;
        var token = current.RenewalAccessToken ?? current.AccessToken;

        if (token.Length == 0)
        {
            return;
        }

        EnsureClientId();
        EnsureClientSecret();
        EnsureHttps(settings.RevokeAddress, nameof(CopilotPlanOptions.RevokeAddress));
        var address = new UriBuilder(settings.RevokeAddress)
        {
            Path = $"/applications/{Uri.EscapeDataString(settings.ClientId)}/grant",
            Query = string.Empty,
            Fragment = string.Empty,
            UserName = string.Empty,
            Password = string.Empty,
        }.Uri;
        using var request = new HttpRequestMessage(HttpMethod.Delete, address)
        {
            Content = JsonContent.Create(new Dictionary<string, string> { ["access_token"] = token }),
        };
        request.Headers.Authorization = new AuthenticationHeaderValue(
            "Basic",
            Convert.ToBase64String(Encoding.ASCII.GetBytes($"{settings.ClientId}:{settings.ClientSecret}")));
        ApplyGitHubHeaders(request);
        using var response = await Auth().SendAsync(request, cancellation);

        if (!response.IsSuccessStatusCode)
        {
            throw ModelProviderException.FromStatus((int)response.StatusCode);
        }
    }

    #endregion

    #region Starting

    private ModelSignInStep BeginReturn(ModelSignInAttempt attempt)
    {
        var settings = options.CurrentValue;
        var query = string.Join(
            '&',
            $"client_id={Uri.EscapeDataString(settings.ClientId)}",
            "response_type=code",
            $"redirect_uri={Uri.EscapeDataString(RedirectFor(attempt, settings).AbsoluteUri)}",
            $"scope={Uri.EscapeDataString(settings.Scope)}",
            $"code_challenge={Base64Url.EncodeToString(SHA256.HashData(Encoding.ASCII.GetBytes(attempt.Verifier)))}",
            "code_challenge_method=S256",
            $"state={Uri.EscapeDataString(attempt.State)}");

        return new ModelSignInStep(new UriBuilder(settings.AuthorizeAddress) { Query = query }.Uri, null, ModelSignInWait.Return);
    }

    private async Task<ModelSignInStep> BeginDevice(CancellationToken cancellation)
    {
        var settings = options.CurrentValue;
        EnsureAbsolute(settings.DeviceCodeAddress, nameof(CopilotPlanOptions.DeviceCodeAddress));
        using var request = Form(
            settings.DeviceCodeAddress,
            new Dictionary<string, string>
            {
                ["client_id"] = settings.ClientId,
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

    private async Task<ModelTokens?> FinishReturn(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation)
    {
        var answer = Read(arrived.Text);
        var stateMatches = answer.State is { } state
            && CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(state), Encoding.UTF8.GetBytes(attempt.State));

        if (answer.Refused || !stateMatches || answer.Code is not { Length: > 0 } code)
        {
            throw new ModelSignInRefusedException();
        }

        EnsureClientSecret();
        var settings = options.CurrentValue;
        var body = TokenBody(settings, new Dictionary<string, string>
        {
            ["grant_type"] = "authorization_code",
            ["code"] = code,
            ["redirect_uri"] = RedirectFor(attempt, settings).AbsoluteUri,
            ["code_verifier"] = attempt.Verifier,
        });

        return await Complete(await AskGitHub(body, null, refreshing: false, cancellation), cancellation);
    }

    private async Task<ModelTokens?> FinishDevice(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        if (attempt.Begun.TryGetValue(DeviceCodeKey, out var deviceCode) is false || deviceCode.Length == 0)
        {
            throw new ModelSignInRefusedException();
        }

        var settings = options.CurrentValue;
        var body = TokenBody(settings, new Dictionary<string, string>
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

    /// <summary>
    /// Asks the token address and reads the token set. An exchange the provider will not make is a refusal. A refresh
    /// answered 400, 401 or 403 with <c>invalid_grant</c> or <c>bad_refresh_token</c> ends the sign-in; anything else
    /// may pass. No message here holds a token, a code or anything the provider sent.
    /// </summary>
    private async Task<ModelTokens> AskGitHub(
        Dictionary<string, string> body,
        ModelTokens? current,
        bool refreshing,
        CancellationToken cancellation)
    {
        var address = options.CurrentValue.TokenAddress;
        EnsureAbsolute(address, nameof(CopilotPlanOptions.TokenAddress));
        using var request = Form(address, body);

        try
        {
            using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
            var status = (int)response.StatusCode;

            if (!response.IsSuccessStatusCode)
            {
                throw await Failure(response, status, refreshing, cancellation);
            }

            using var document = await ReadAnswer(response, cancellation);
            var tokens = ToGitHubTokens(document.RootElement, current);
            return refreshing ? tokens : await WithAccount(tokens, cancellation);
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

    private static void EnsureHttps(Uri address, string name)
    {
        EnsureAbsolute(address, name);
        if (address.Scheme != Uri.UriSchemeHttps)
        {
            throw ModelProviderException.FromRefusal(
                $"The server setting {CopilotPlanOptions.Section}:{name} is not HTTPS. Ask the operator to correct it.");
        }
    }

    private static async Task<Exception> Failure(HttpResponseMessage response, int status, bool refreshing, CancellationToken cancellation)
    {
        if (!refreshing)
        {
            return status is >= 400 and < 500 and not 408 and not 429
                ? new ModelSignInRefusedException()
                : ModelProviderException.FromStatus(status);
        }

        if (status is 400 or 401 or 403 && await ErrorCode(response, cancellation) is { } code
            && (code is "invalid_grant" or "bad_refresh_token" || code.StartsWith("refresh_token_", StringComparison.Ordinal)))
        {
            return new SignInEndedException();
        }

        if (status is 401 or 403)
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
            : current?.Scopes ?? options.CurrentValue.Scope.Split(' ', StringSplitOptions.RemoveEmptyEntries);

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
        var address = options.CurrentValue.CopilotTokenAddress;
        EnsureAbsolute(address, nameof(CopilotPlanOptions.CopilotTokenAddress));
        using var request = new HttpRequestMessage(HttpMethod.Get, address);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", github.AccessToken);
        ApplyCopilotHeaders(request);

        try
        {
            using var response = await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
            if (!response.IsSuccessStatusCode)
            {
                var status = (int)response.StatusCode;
                throw status is 401 or 403
                    ? new SignInEndedException()
                    : ModelProviderException.FromStatus(status);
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
            using var request = new HttpRequestMessage(HttpMethod.Get, options.CurrentValue.UserAddress);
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

    private static Dictionary<string, string> TokenBody(CopilotPlanOptions settings, Dictionary<string, string> fields)
    {
        fields["client_id"] = settings.ClientId;

        if (settings.ClientSecret.Length > 0)
        {
            fields["client_secret"] = settings.ClientSecret;
        }

        return fields;
    }

    private static async Task<JsonDocument> ReadAnswer(HttpResponseMessage response, CancellationToken cancellation) =>
        await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "sign-in answer", cancellation);

    private void EnsureClientId()
    {
        if (options.CurrentValue.ClientId.Length == 0)
        {
            throw ModelProviderException.FromRefusal(
                $"The operator has not set the GitHub app's client id. Set {CopilotPlanOptions.Section}:{nameof(CopilotPlanOptions.ClientId)}.");
        }
    }

    private void EnsureClientSecret()
    {
        if (options.CurrentValue.ClientSecret.Length == 0)
        {
            throw ModelProviderException.FromRefusal(
                $"The operator has not set the GitHub app's client secret. Set {CopilotPlanOptions.Section}:{nameof(CopilotPlanOptions.ClientSecret)}.");
        }
    }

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

    private static Uri RedirectFor(ModelSignInAttempt attempt, CopilotPlanOptions settings) =>
        attempt.RedirectUri is { } listening
            ? new UriBuilder(settings.RedirectUri) { Port = listening.Port }.Uri
            : settings.RedirectUri;

    private static Answer Read(string text)
    {
        var value = text.Trim();

        if (value.Length == 0)
        {
            return new Answer(null, null, Refused: false);
        }

        if (Uri.TryCreate(value, UriKind.Absolute, out var address)
            && (address.Scheme == Uri.UriSchemeHttp || address.Scheme == Uri.UriSchemeHttps))
        {
            return FromQuery(address.Query);
        }

        return value.Contains('=', StringComparison.Ordinal) ? FromQuery(value) : new Answer(value, null, Refused: false);
    }

    private static Answer FromQuery(string query)
    {
        var values = new Dictionary<string, string>(StringComparer.Ordinal);

        foreach (var pair in query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var parts = pair.Split('=', 2);
            values[Uri.UnescapeDataString(parts[0].Replace('+', ' '))] =
                parts.Length > 1 ? Uri.UnescapeDataString(parts[1].Replace('+', ' ')) : string.Empty;
        }

        return new Answer(values.GetValueOrDefault("code"), values.GetValueOrDefault("state"), values.ContainsKey("error"));
    }

    private static bool IsLoopback(Uri address) =>
        address.IsLoopback || string.Equals(address.Host, "localhost", StringComparison.OrdinalIgnoreCase);

    #endregion

    #region Nested Types

    /// <summary>A code and its state as they came back, or a refusal. It holds a one-time code, so it prints nothing of it.</summary>
    private sealed record Answer(string? Code, string? State, bool Refused)
    {
        public override string ToString() => nameof(Answer);
    }

    #endregion
}
