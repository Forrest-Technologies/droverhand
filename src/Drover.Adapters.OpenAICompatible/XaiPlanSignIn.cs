namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Signs a person in to their own xAI plan with a device code. The desktop app may be listening, and that address is
/// accepted so the sign-in can start, but the flow never sends it: every attempt polls. A plan token is a personal
/// plan, so a hosted server refuses the kind before this runs. See <see cref="XaiPlanOptions"/> for the sources.
/// </summary>
public sealed class XaiPlanSignIn(
    IHttpClientFactory httpClients,
    IOptionsMonitor<XaiPlanOptions> options,
    TimeProvider time) : IModelSignIn
{
    #region Private Fields

    public const string ConnectionKind = "xai_signin";

    public const string HttpClientName = "drover-xai-signin";

    private const string DeviceGrant = "urn:ietf:params:oauth:grant-type:device_code";

    private const string DeviceCodeKey = "device_code";

    private const int MaxAnswerBytes = 64 * 1024;

    private static readonly TimeSpan longestCode = TimeSpan.FromMinutes(15);

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public string DisplayName => "Grok plan";

    public bool IsPersonalPlan => true;

    /// <summary>The provider has no return to this server. A device that cannot listen polls, the same as one that can.</summary>
    public bool CanReturnToServer => false;

    #endregion

    #region Interface Implementations

    /// <summary>
    /// No address, or any loopback <c>http</c> address with no query, fragment or user info. The address is not sent
    /// to the provider. Any other host is refused, so a device cannot name somewhere else.
    /// </summary>
    public bool AcceptsRedirect(Uri? redirectUri)
    {
        if (redirectUri is null)
        {
            return true;
        }

        return redirectUri.IsAbsoluteUri
            && redirectUri.Scheme == Uri.UriSchemeHttp
            && IsLoopback(redirectUri)
            && redirectUri.Query.Length == 0
            && redirectUri.Fragment.Length == 0
            && redirectUri.UserInfo.Length == 0;
    }

    public async Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        EnsureClientId();
        var settings = options.CurrentValue;
        EnsureAbsolute(settings.StartAddress, nameof(XaiPlanOptions.StartAddress));
        var fields = new Dictionary<string, string>
        {
            ["client_id"] = settings.ClientId,
            ["scope"] = settings.Scopes,
        };

        if (settings.Referrer.Length > 0)
        {
            fields["referrer"] = settings.Referrer;
        }

        using var request = Form(settings.StartAddress, fields);
        using var response = await Send(request, cancellation);

        if (!response.IsSuccessStatusCode)
        {
            throw ModelProviderException.FromStatus((int)response.StatusCode);
        }

        try
        {
            using var document = await ReadAnswer(response, cancellation);
            return ToStep(document.RootElement);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
    }

    public Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation)
    {
        if (attempt.Begun.TryGetValue(DeviceCodeKey, out var deviceCode) is false || deviceCode.Length == 0)
        {
            throw new ModelSignInRefusedException();
        }

        var settings = options.CurrentValue;
        EnsureAbsolute(settings.TokenAddress, nameof(XaiPlanOptions.TokenAddress));
        return Ask(new Dictionary<string, string>
        {
            ["grant_type"] = DeviceGrant,
            ["client_id"] = settings.ClientId,
            [DeviceCodeKey] = deviceCode,
        }, current: null, refreshing: false, cancellation);
    }

    public async Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation)
    {
        if (current.RefreshToken is not { Length: > 0 } refreshToken)
        {
            throw new SignInEndedException();
        }

        EnsureClientId();
        var settings = options.CurrentValue;
        EnsureAbsolute(settings.TokenAddress, nameof(XaiPlanOptions.TokenAddress));
        return await Ask(new Dictionary<string, string>
        {
            ["grant_type"] = "refresh_token",
            ["client_id"] = settings.ClientId,
            ["refresh_token"] = refreshToken,
        }, current, refreshing: true, cancellation) ?? throw ModelProviderException.FromMalformedResponse();
    }

    /// <summary>No revoke call is known. Signing out deletes Drover's copy.</summary>
    public Task Revoke(ModelTokens current, CancellationToken cancellation) => Task.CompletedTask;

    #endregion

    #region Token Requests

    /// <summary>
    /// Asks the token address. A poll with <c>authorization_pending</c> returns null. <c>slow_down</c> asks Drover to
    /// wait. A denied or expired device code refuses the attempt. A refresh whose body names <c>invalid_grant</c> or a
    /// <c>refresh_token_</c> code ends the sign-in. Anything else may pass. No message here holds a token.
    /// </summary>
    private async Task<ModelTokens?> Ask(
        Dictionary<string, string> body,
        ModelTokens? current,
        bool refreshing,
        CancellationToken cancellation)
    {
        using var request = Form(options.CurrentValue.TokenAddress, body);
        using var response = await Send(request, cancellation);
        var status = (int)response.StatusCode;
        JsonDocument document;

        try
        {
            document = await ReadAnswer(response, cancellation);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw response.IsSuccessStatusCode
                ? ModelProviderException.FromMalformedResponse()
                : ModelProviderException.FromStatus(status);
        }

        using (document)
        {
            var root = document.RootElement;
            var error = root.ValueKind is JsonValueKind.Object ? Text(root, "error") : null;

            if (!refreshing)
            {
                if (Text(root, "access_token") is { Length: > 0 })
                {
                    return ToTokens(root, current);
                }

                if (error is "authorization_pending")
                {
                    return null;
                }

                if (error is "slow_down")
                {
                    throw SlowDown(root);
                }

                if (error is "access_denied" or "authorization_denied" or "expired_token")
                {
                    throw new ModelSignInRefusedException();
                }

                throw response.IsSuccessStatusCode
                    ? ModelProviderException.FromMalformedResponse()
                    : ModelProviderException.FromStatus(status);
            }

            if (status is 400 or 401 or 403
                && error is { } code
                && (code is "invalid_grant" || code.StartsWith("refresh_token_", StringComparison.Ordinal)))
            {
                throw new SignInEndedException();
            }

            if (Text(root, "access_token") is not { Length: > 0 })
            {
                throw response.IsSuccessStatusCode
                    ? ModelProviderException.FromMalformedResponse()
                    : ModelProviderException.FromStatus(status);
            }

            return ToTokens(root, current);
        }
    }

    private ModelTokens ToTokens(JsonElement answer, ModelTokens? current)
    {
        if (answer.ValueKind is not JsonValueKind.Object || Text(answer, "access_token") is not { Length: > 0 } accessToken)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var seconds = WholeSeconds(answer, "expires_in");
        var lifetime = seconds is > 0 ? TimeSpan.FromSeconds(seconds.Value) : TimeSpan.FromHours(1);
        var scopes = Text(answer, "scope") is { Length: > 0 } granted
            ? granted.Split(' ', StringSplitOptions.RemoveEmptyEntries)
            : current?.Scopes ?? options.CurrentValue.Scopes.Split(' ', StringSplitOptions.RemoveEmptyEntries);

        return new ModelTokens
        {
            AccessToken = accessToken,
            RefreshToken = Text(answer, "refresh_token") is { Length: > 0 } refresh ? refresh : current?.RefreshToken,
            ExpiresAt = time.GetUtcNow() + lifetime,
            Scopes = scopes,
            AccountLabel = current?.AccountLabel,
            Details = current?.Details ?? new Dictionary<string, string>(StringComparer.Ordinal),
        };
    }

    private ModelSignInStep ToStep(JsonElement root)
    {
        var deviceCode = Text(root, DeviceCodeKey);
        var userCode = Text(root, "user_code");
        var expiresIn = WholeSeconds(root, "expires_in");
        var address = Https(Text(root, "verification_uri_complete")) ?? Https(Text(root, "verification_uri"));

        if (deviceCode is null || userCode is null || expiresIn is null || address is null)
        {
            throw address is null && (Text(root, "verification_uri_complete") is not null || Text(root, "verification_uri") is not null)
                ? ModelProviderException.FromRefusal("The provider returned a verification address that is not a web address.")
                : ModelProviderException.FromMalformedResponse();
        }

        var intervalSeconds = WholeSeconds(root, "interval");

        return new ModelSignInStep(address, userCode, ModelSignInWait.Poll)
        {
            Interval = intervalSeconds is > 0 ? TimeSpan.FromSeconds(intervalSeconds.Value) : null,
            Lifetime = TimeSpan.FromSeconds(Math.Min(expiresIn.Value, (int)longestCode.TotalSeconds)),
            Kept = new Dictionary<string, string>(StringComparer.Ordinal) { [DeviceCodeKey] = deviceCode },
        };
    }

    #endregion

    #region Requests

    private async Task<HttpResponseMessage> Send(HttpRequestMessage request, CancellationToken cancellation)
    {
        try
        {
            return await Auth().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
        }
        catch (Exception exception) when (ProtocolFailureMapping.TryMap(exception, out var mapped))
        {
            throw mapped;
        }
    }

    private HttpClient Auth() => httpClients.CreateClient(HttpClientName);

    private static HttpRequestMessage Form(Uri address, Dictionary<string, string> body)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, address) { Content = new FormUrlEncodedContent(body) };
        request.Headers.Accept.Clear();
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        return request;
    }

    private static async Task<JsonDocument> ReadAnswer(HttpResponseMessage response, CancellationToken cancellation) =>
        await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "sign-in answer", cancellation);

    private void EnsureClientId()
    {
        if (options.CurrentValue.ClientId.Length == 0)
        {
            throw ModelProviderException.FromRefusal(
                $"The operator has not set the xAI app's client id. Set {XaiPlanOptions.Section}:{nameof(XaiPlanOptions.ClientId)}.");
        }
    }

    private static void EnsureAbsolute(Uri address, string name)
    {
        if (!address.IsAbsoluteUri)
        {
            throw ModelProviderException.FromRefusal(
                $"The server setting {XaiPlanOptions.Section}:{name} is not a whole address. Ask the operator to correct it.");
        }
    }

    private static ModelSignInSlowDownException SlowDown(JsonElement root)
    {
        var interval = WholeSeconds(root, "interval");
        return new ModelSignInSlowDownException(interval is > 0 ? TimeSpan.FromSeconds(interval.Value) : null);
    }

    private static string? Text(JsonElement element, string name) =>
        element.ValueKind is JsonValueKind.Object
        && element.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    private static int? WholeSeconds(JsonElement element, string name)
    {
        if (element.ValueKind is not JsonValueKind.Object
            || !element.TryGetProperty(name, out var value)
            || value.ValueKind is not JsonValueKind.Number
            || !value.TryGetInt64(out var number)
            || number <= 0
            || number > int.MaxValue)
        {
            return null;
        }

        return (int)number;
    }

    private static Uri? Https(string? text) =>
        Uri.TryCreate(text, UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps ? address : null;

    private static bool IsLoopback(Uri address) =>
        address.IsLoopback || string.Equals(address.Host, "localhost", StringComparison.OrdinalIgnoreCase);

    #endregion
}
