namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Signs a person in to Poe with an app the operator registered: authorization code with PKCE. The exchange answers
/// an API key that belongs to the person. The key has no refresh. When the provider names an end, the hourly renewal
/// takes the sign-in up and <see cref="Refresh"/> ends it once that time has passed; otherwise <see cref="Refresh"/>
/// hands back what it was given. The provider offers the flow to any registered app, so it is not a personal plan.
/// See <see cref="PoeSignInOptions"/> for the sources.
/// </summary>
public sealed class PoeSignIn(IHttpClientFactory httpClients, IOptionsMonitor<PoeSignInOptions> options, TimeProvider time) : IModelSignIn
{
    #region Private Fields

    public const string ConnectionKind = "poe_signin";

    public const string HttpClientName = "drover-poe-signin";

    private const int MaxAnswerBytes = 64 * 1024;

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public string DisplayName => "Poe";

    public bool IsPersonalPlan => false;

    /// <summary>
    /// False. The provider accepts localhost, or a redirect the operator registered exactly. This server's return
    /// address holds a new attempt id every time, so it cannot be registered. Web and phone sign-in is not offered.
    /// </summary>
    public bool CanReturnToServer => false;

    #endregion

    #region Interface Implementations

    public bool AcceptsRedirect(Uri? redirectUri)
    {
        var configured = options.CurrentValue.RedirectUri;

        return redirectUri is { IsAbsoluteUri: true } candidate
            && candidate.Scheme == configured.Scheme
            && candidate.AbsolutePath == configured.AbsolutePath
            && candidate.Query.Length == 0
            && candidate.Fragment.Length == 0
            && candidate.UserInfo.Length == 0
            && (string.Equals(candidate.Host, configured.Host, StringComparison.OrdinalIgnoreCase) || (IsLoopback(candidate) && IsLoopback(configured)));
    }

    public Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        EnsureClientId();

        if (attempt.RedirectUri is not { } redirect)
        {
            // The server never starts this kind without a return address: it refuses one from a device that cannot
            // listen unless it has its own https address to give.
            throw new InvalidOperationException("A Poe sign-in needs a return address.");
        }

        var settings = options.CurrentValue;
        EnsureAbsolute(settings.AuthorizeAddress, nameof(PoeSignInOptions.AuthorizeAddress));
        var callback = IsLoopback(redirect) && redirect.Scheme == "http" ? new UriBuilder(redirect) { Host = "localhost" }.Uri : redirect;
        var challenge = Base64Url(SHA256.HashData(Encoding.ASCII.GetBytes(attempt.Verifier)));
        var query = string.Join(
            '&',
            $"client_id={Uri.EscapeDataString(settings.ClientId)}",
            $"redirect_uri={Uri.EscapeDataString(callback.AbsoluteUri)}",
            "response_type=code",
            $"scope={Uri.EscapeDataString(settings.Scope)}",
            $"code_challenge={challenge}",
            "code_challenge_method=S256",
            $"state={Uri.EscapeDataString(attempt.State)}");
        var address = new UriBuilder(settings.AuthorizeAddress) { Query = query }.Uri;

        return Task.FromResult(new ModelSignInStep(address, null, ModelSignInWait.Return));
    }

    public async Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation)
    {
        Dictionary<string, string> answer;

        try
        {
            answer = ReadQuery(arrived.Text);
        }
        catch (UriFormatException)
        {
            throw new ModelSignInRefusedException();
        }

        var stateMatches = answer.TryGetValue("state", out var state)
            && state.Length == attempt.State.Length
            && CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(state), Encoding.UTF8.GetBytes(attempt.State));

        if (answer.ContainsKey("error") || !stateMatches || !answer.TryGetValue("code", out var code) || code.Length == 0)
        {
            throw new ModelSignInRefusedException();
        }

        return await Exchange(code, attempt.Verifier, CallbackOf(attempt), cancellation);
    }

    /// <summary>A key has no refresh. One with an end is over once that time has passed; any other is handed back.</summary>
    public Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation)
    {
        if (current.ExpiresAt is { } end && end <= time.GetUtcNow())
        {
            throw new SignInEndedException();
        }

        return Task.FromResult(current);
    }

    /// <summary>The provider has no call a key can make to end itself; signing out deletes Drover's copy.</summary>
    public Task Revoke(ModelTokens current, CancellationToken cancellation) => Task.CompletedTask;

    #endregion

    #region Private Methods

    /// <summary>Trades the one-time code and the verifier for the person's key. No message here holds the key or the code.</summary>
    private async Task<ModelTokens> Exchange(string code, string verifier, Uri callback, CancellationToken cancellation)
    {
        var settings = options.CurrentValue;
        EnsureAbsolute(settings.TokenAddress, nameof(PoeSignInOptions.TokenAddress));
        using var request = new HttpRequestMessage(HttpMethod.Post, settings.TokenAddress)
        {
            Content = new FormUrlEncodedContent(new Dictionary<string, string>
            {
                ["grant_type"] = "authorization_code",
                ["client_id"] = settings.ClientId,
                ["code"] = code,
                ["redirect_uri"] = callback.AbsoluteUri,
                ["code_verifier"] = verifier,
            }),
        };

        try
        {
            using var response = await httpClients.CreateClient(HttpClientName).SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);

            if (!response.IsSuccessStatusCode)
            {
                // A code the provider will not exchange is a refusal; a provider that is down or busy is not.
                throw (int)response.StatusCode is >= 400 and < 500 and not 408 and not 429
                    ? new ModelSignInRefusedException()
                    : ModelProviderException.FromStatus((int)response.StatusCode);
            }

            using var document = await BoundedResponse.ReadJson(response.Content, MaxAnswerBytes, "sign-in answer", cancellation);
            var root = document.RootElement;

            if (root.ValueKind is not JsonValueKind.Object
                || !root.TryGetProperty("api_key", out var key)
                || key.ValueKind is not JsonValueKind.String
                || key.GetString() is not { Length: > 0 } value)
            {
                throw ModelProviderException.FromMalformedResponse();
            }

            DateTimeOffset? expiresAt = null;

            if (root.TryGetProperty("api_key_expires_in", out var expires)
                && expires.ValueKind is JsonValueKind.Number
                && expires.TryGetInt64(out var seconds)
                && seconds > 0)
            {
                expiresAt = seconds <= (long)TimeSpan.FromDays(3650).TotalSeconds
                    ? time.GetUtcNow() + TimeSpan.FromSeconds(seconds)
                    : throw ModelProviderException.FromMalformedResponse();
            }

            return new ModelTokens { AccessToken = value, ExpiresAt = expiresAt };
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (ProtocolFailureMapping.TryMap(exception, out var mapped))
        {
            throw mapped;
        }
    }

    private Uri CallbackOf(ModelSignInAttempt attempt)
    {
        var redirect = attempt.RedirectUri ?? options.CurrentValue.RedirectUri;
        return IsLoopback(redirect) && redirect.Scheme == "http" ? new UriBuilder(redirect) { Host = "localhost" }.Uri : redirect;
    }

    private void EnsureClientId()
    {
        if (options.CurrentValue.ClientId.Length == 0)
        {
            throw ModelProviderException.FromRefusal(
                $"The operator has not set the Poe app's client id. Set {PoeSignInOptions.Section}:{nameof(PoeSignInOptions.ClientId)}. Register the app at https://poe.com/api/clients.");
        }
    }

    private static void EnsureAbsolute(Uri address, string name)
    {
        if (!address.IsAbsoluteUri)
        {
            throw ModelProviderException.FromRefusal(
                $"The server setting {PoeSignInOptions.Section}:{name} is not a whole address. Ask the operator to correct it.");
        }
    }

    private static bool IsLoopback(Uri address) =>
        address.IsLoopback || string.Equals(address.Host, "localhost", StringComparison.OrdinalIgnoreCase);

    private static string Base64Url(byte[] bytes) => Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');

    /// <summary>The query string the device received, with or without its leading <c>?</c>. A name given twice is not trusted.</summary>
    private static Dictionary<string, string> ReadQuery(string text)
    {
        Dictionary<string, string> fields = [with(StringComparer.Ordinal)];
        HashSet<string> repeated = [with(StringComparer.Ordinal)];

        foreach (var pair in text.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var parts = pair.Split('=', 2);
            var name = Unescape(parts[0]);

            if (!fields.TryAdd(name, parts.Length > 1 ? Unescape(parts[1]) : string.Empty))
            {
                repeated.Add(name);
            }
        }

        foreach (var name in repeated)
        {
            fields.Remove(name);
        }

        return fields;
    }

    private static string Unescape(string value) => Uri.UnescapeDataString(value.Replace('+', ' '));

    #endregion
}
