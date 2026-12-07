namespace Drover.Adapters.GitHub;

/// <summary>
/// GitHub as a git host. Through the operator's GitHub App, a person signs in with the app's device flow; their user
/// token is used once to list the app's installations they can reach, then revoked when the app's secret is set, and
/// never kept. Each credential is an installation token the app asks for with its private key, narrowed to the
/// repositories and permissions of one bot's access. GitHub ends it within an hour. Alternatively a person pastes a
/// personal access token, which is checked here and then kept by the caller in the secret vault; it needs no app.
/// </summary>
public sealed class GitHubHost(IHttpClientFactory httpClients, IOptionsMonitor<GitHubOptions> options, TimeProvider time, ILogger<GitHubHost> logger)
    : IGitHost
{
    #region Private Fields

    public const string HttpClientName = "drover-github";

    private const string DeviceGrant = "urn:ietf:params:oauth:grant-type:device_code";

    private const int MaxAnswerBytes = 1024 * 1024;

    private const int PageSize = 100;

    /// <summary>The most pages of installations or repositories read. Ten pages of a hundred is plenty for one person's choice.</summary>
    private const int MaxPages = 10;

    private const string Unreachable = "GitHub could not be reached just now. Try again shortly.";

    private const string Unreadable = "GitHub answered in a way this server does not read. Try again shortly.";

    #endregion

    #region Properties

    public string Kind => "github";

    public string DisplayName => "GitHub";

    public string GitHost => options.CurrentValue.GitHost;

    public string? SetupProblem => options.CurrentValue switch
    {
        { ClientId.Length: 0 } or { PrivateKey.Length: 0 } =>
            "This server has no GitHub app yet. Its operator registers one and sets its client id and private key, as the self-hosting guide describes.",
        { AppSlug.Length: 0 } => "This server's GitHub app has no name set. Its operator sets the app's name, as the self-hosting guide describes.",
        _ => null,
    };

    public Uri? InstallAddress => options.CurrentValue.AppSlug is { Length: > 0 } slug
        ? new Uri(options.CurrentValue.WebAddress, $"apps/{Uri.EscapeDataString(slug)}/installations/new")
        : null;

    public bool AcceptsTokens => true;

    #endregion

    #region Interface Implementations

    public async Task<GitSignInStep> BeginSignIn(CancellationToken cancellationToken)
    {
        var settings = Ready();
        using var request = Form(new Uri(settings.WebAddress, "login/device/code"), new() { ["client_id"] = settings.ClientId });
        using var document = await Send(request, cancellationToken);
        var root = document.RootElement;

        if (Text(root, "device_code") is not { } deviceCode
            || Text(root, "user_code") is not { } userCode
            || Text(root, "verification_uri") is not { } verification
            || !Uri.TryCreate(verification, UriKind.Absolute, out var address)
            || address.Scheme != Uri.UriSchemeHttps
            || Number(root, "expires_in") is not { } expiresIn)
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable);
        }

        var interval = TimeSpan.FromSeconds(Math.Clamp(Number(root, "interval") ?? 5, 1, 60));
        return new GitSignInStep(address, userCode, deviceCode, interval, TimeSpan.FromSeconds(Math.Clamp(expiresIn, 60, 900)));
    }

    public async Task<GitSignInPoll> PollSignIn(string deviceCode, CancellationToken cancellationToken)
    {
        var settings = Ready();
        using var request = Form(
            new Uri(settings.WebAddress, "login/oauth/access_token"),
            new() { ["client_id"] = settings.ClientId, ["device_code"] = deviceCode, ["grant_type"] = DeviceGrant });
        using var document = await Send(request, cancellationToken);
        var root = document.RootElement;

        switch (Text(root, "error"))
        {
            case "authorization_pending":
                return GitSignInPoll.Waiting;
            case "slow_down":
                return GitSignInPoll.SlowDown;
            case "expired_token":
                return GitSignInPoll.Expired;
            case { }:
                return GitSignInPoll.Refused;
        }

        if (Text(root, "access_token") is not { Length: > 0 } userToken)
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable);
        }

        try
        {
            return new GitSignInPoll(GitSignInState.Done, await ListInstallations(userToken, cancellationToken));
        }
        finally
        {
            await Revoke(userToken);
        }
    }

    public async Task<IReadOnlyList<GitHostAccount>> ListTokenAccounts(string token, CancellationToken cancellationToken)
    {
        using var self = Api(HttpMethod.Get, "user", token);
        using var me = await Send(self, cancellationToken, byToken: true);

        if (Text(me.RootElement, "login")?.ToLowerInvariant() is not { } own || !GitRules.IsLogin(own))
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable);
        }

        Dictionary<string, GitAccountKind> owners = new(StringComparer.Ordinal) { [own] = GitAccountKind.User };

        // Organizations the person belongs to. A token that may not list them (a fine-grained one) still reaches
        // the owners of the repositories it was given, read next.
        for (var page = 1; page <= MaxPages; page++)
        {
            JsonDocument document;

            try
            {
                using var request = Api(HttpMethod.Get, $"user/orgs?per_page={PageSize}&page={page}", token);
                document = await Send(request, cancellationToken, byToken: true);
            }
            catch (GitHostException failure) when (failure.Failure is GitHostFailure.Refused)
            {
                logger.LogInformation("A GitHub token may not list organizations: {Failure}", failure.Failure);
                break;
            }

            using (document)
            {
                var list = document.RootElement;

                if (list.ValueKind is not JsonValueKind.Array)
                {
                    throw new GitHostException(GitHostFailure.Malformed, Unreadable);
                }

                foreach (var item in list.EnumerateArray())
                {
                    Owner(owners, item, GitAccountKind.Organization);
                }

                if (list.GetArrayLength() < PageSize)
                {
                    break;
                }
            }
        }

        foreach (var repository in await TokenRepositoryItems(token, cancellationToken))
        {
            if (repository.TryGetProperty("owner", out var owner))
            {
                Owner(owners, owner, null);
            }
        }

        return [.. owners
            .OrderBy(pair => pair.Key == own ? 0 : 1)
            .ThenBy(pair => pair.Key, StringComparer.Ordinal)
            .Select(pair => new GitHostAccount(GitRules.TokenAccountId(pair.Key), pair.Key, pair.Value))];
    }

    public async Task<IReadOnlyList<GitRepository>> ListTokenRepositories(string token, string login, CancellationToken cancellationToken) =>
        [.. (await TokenRepositoryItems(token, cancellationToken))
            .Where(item => item.TryGetProperty("owner", out var owner) && string.Equals(Text(owner, "login"), login, StringComparison.OrdinalIgnoreCase))
            .Select(item => Text(item, "name") is { } name ? new GitRepository(name.ToLowerInvariant(), item.TryGetProperty("private", out var hidden) && hidden.ValueKind is JsonValueKind.True) : null)
            .OfType<GitRepository>()
            .OrderBy(repository => repository.Name, StringComparer.Ordinal)];

    public async Task<IReadOnlyList<GitRepository>> ListRepositories(string accountId, CancellationToken cancellationToken)
    {
        var token = await InstallationToken(accountId, body: null, cancellationToken);
        List<GitRepository> repositories = [];

        for (var page = 1; page <= MaxPages; page++)
        {
            using var request = Api(HttpMethod.Get, $"installation/repositories?per_page={PageSize}&page={page}", token.Password);
            using var document = await Send(request, cancellationToken);

            if (!document.RootElement.TryGetProperty("repositories", out var list) || list.ValueKind is not JsonValueKind.Array)
            {
                throw new GitHostException(GitHostFailure.Malformed, Unreadable);
            }

            repositories.AddRange(list.EnumerateArray()
                .Select(item => Text(item, "name") is { } name ? new GitRepository(name.ToLowerInvariant(), item.TryGetProperty("private", out var hidden) && hidden.ValueKind is JsonValueKind.True) : null)
                .OfType<GitRepository>());

            if (list.GetArrayLength() < PageSize)
            {
                break;
            }
        }

        return [.. repositories.OrderBy(repository => repository.Name, StringComparer.Ordinal)];
    }

    public Task<GitCredential> IssueCredential(GitCredentialRequest request, CancellationToken cancellationToken)
    {
        var body = new JsonObject
        {
            ["permissions"] = request.Access is GitAccessLevel.Write
                ? new JsonObject { ["contents"] = "write", ["pull_requests"] = "write", ["metadata"] = "read" }
                : new JsonObject { ["contents"] = "read", ["metadata"] = "read" },
        };

        if (request.Repositories.Count > 0)
        {
            body["repositories"] = new JsonArray([.. request.Repositories.Select(name => JsonValue.Create(name))]);
        }

        return InstallationToken(request.AccountId, body, cancellationToken);
    }

    #endregion

    #region Sign-in

    private async Task<IReadOnlyList<GitHostAccount>> ListInstallations(string userToken, CancellationToken cancellationToken)
    {
        List<GitHostAccount> accounts = [];

        for (var page = 1; page <= MaxPages; page++)
        {
            using var request = Api(HttpMethod.Get, $"user/installations?per_page={PageSize}&page={page}", userToken);
            using var document = await Send(request, cancellationToken);

            if (!document.RootElement.TryGetProperty("installations", out var list) || list.ValueKind is not JsonValueKind.Array)
            {
                throw new GitHostException(GitHostFailure.Malformed, Unreadable);
            }

            accounts.AddRange(list.EnumerateArray().Select(Installation).OfType<GitHostAccount>());

            if (list.GetArrayLength() < PageSize)
            {
                break;
            }
        }

        return [.. accounts.OrderBy(account => account.Login, StringComparer.Ordinal)];
    }

    private static GitHostAccount? Installation(JsonElement item)
    {
        if (!item.TryGetProperty("id", out var id) || !id.TryGetInt64(out var number)
            || !item.TryGetProperty("account", out var account)
            || Text(account, "login") is not { } login)
        {
            return null;
        }

        var lowered = login.ToLowerInvariant();
        var kind = Text(account, "type") is "Organization" ? GitAccountKind.Organization : GitAccountKind.User;
        return GitRules.IsLogin(lowered) ? new GitHostAccount(number.ToString(CultureInfo.InvariantCulture), lowered, kind) : null;
    }

    private async Task Revoke(string userToken)
    {
        var settings = options.CurrentValue;

        if (settings.ClientSecret.Length == 0)
        {
            return;
        }

        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Delete, new Uri(settings.ApiAddress, $"applications/{Uri.EscapeDataString(settings.ClientId)}/token"))
            {
                Content = JsonContent.Create(new Dictionary<string, string> { ["access_token"] = userToken }),
            };
            request.Headers.Authorization = new AuthenticationHeaderValue(
                "Basic",
                Convert.ToBase64String(Encoding.ASCII.GetBytes($"{settings.ClientId}:{settings.ClientSecret}")));
            ApplyHeaders(request);
            using var response = await Client().SendAsync(request, CancellationToken.None);
        }
        // The token was only read from; GitHub ends it on its own. Not hearing the revoke is not a failed sign-in.
#pragma warning disable DRV0005
        catch (Exception exception) when (exception is HttpRequestException or IOException or TaskCanceledException)
        {
            logger.LogInformation("GitHub did not confirm that a sign-in token was revoked");
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region Personal Access Tokens

    /// <summary>
    /// The repositories a token can read, with their owners, up to ten pages. The elements are cloned so they outlive
    /// the answers they were read from.
    /// </summary>
    private async Task<List<JsonElement>> TokenRepositoryItems(string token, CancellationToken cancellationToken)
    {
        List<JsonElement> items = [];

        for (var page = 1; page <= MaxPages; page++)
        {
            using var request = Api(
                HttpMethod.Get,
                $"user/repos?per_page={PageSize}&page={page}&sort=full_name&affiliation=owner,collaborator,organization_member",
                token);
            using var document = await Send(request, cancellationToken, byToken: true);
            var list = document.RootElement;

            if (list.ValueKind is not JsonValueKind.Array)
            {
                throw new GitHostException(GitHostFailure.Malformed, Unreadable);
            }

            items.AddRange(list.EnumerateArray().Select(item => item.Clone()));

            if (list.GetArrayLength() < PageSize)
            {
                break;
            }
        }

        return items;
    }

    /// <summary>Adds an owner an answer named, unless its login is not one this server stores or it is already listed.</summary>
    private static void Owner(Dictionary<string, GitAccountKind> owners, JsonElement item, GitAccountKind? fallback)
    {
        if (Text(item, "login")?.ToLowerInvariant() is not { } login || !GitRules.IsLogin(login))
        {
            return;
        }

        var kind = Text(item, "type") switch
        {
            "Organization" => GitAccountKind.Organization,
            "User" => GitAccountKind.User,
            _ => fallback,
        };

        if (kind is { } known)
        {
            owners.TryAdd(login, known);
        }
    }

    #endregion

    #region Installation Tokens

    private async Task<GitCredential> InstallationToken(string accountId, JsonObject? body, CancellationToken cancellationToken)
    {
        var settings = Ready();

        if (!long.TryParse(accountId, NumberStyles.None, CultureInfo.InvariantCulture, out var installation))
        {
            throw new GitHostException(GitHostFailure.Refused, "That account is not one this server connected.");
        }

        using var request = Api(HttpMethod.Post, $"app/installations/{installation}/access_tokens", null);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AppJwt(settings));
        request.Content = body is null ? null : new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json");
        using var document = await Send(request, cancellationToken);
        var root = document.RootElement;

        if (Text(root, "token") is not { Length: > 0 } token
            || Text(root, "expires_at") is not { } expires
            || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt))
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable);
        }

        return new GitCredential("x-access-token", token, expiresAt);
    }

    /// <summary>The app's own short proof of who it is: a JSON web token signed with its private key, valid nine minutes.</summary>
    private string AppJwt(GitHubOptions settings)
    {
        var now = time.GetUtcNow().ToUnixTimeSeconds();
        var header = Base64Url.EncodeToString("""{"alg":"RS256","typ":"JWT"}"""u8);
        var payload = Base64Url.EncodeToString(JsonSerializer.SerializeToUtf8Bytes(new JsonObject
        {
            ["iat"] = now - 60,
            ["exp"] = now + 540,
            ["iss"] = settings.ClientId,
        }));
        using var key = RSA.Create();

        try
        {
            key.ImportFromPem(settings.PrivateKey);
        }
        catch (ArgumentException exception)
        {
            throw new GitHostException(GitHostFailure.NotSetUp, "This server's GitHub app key cannot be read. Its operator sets the key again.", exception);
        }

        var signature = key.SignData(Encoding.ASCII.GetBytes($"{header}.{payload}"), HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
        return $"{header}.{payload}.{Base64Url.EncodeToString(signature)}";
    }

    #endregion

    #region Wire

    private GitHubOptions Ready()
    {
        if (SetupProblem is { } problem)
        {
            throw new GitHostException(GitHostFailure.NotSetUp, problem);
        }

        return options.CurrentValue;
    }

    private HttpRequestMessage Api(HttpMethod method, string path, string? bearer)
    {
        var request = new HttpRequestMessage(method, new Uri(options.CurrentValue.ApiAddress, path));
        ApplyHeaders(request);

        if (bearer is not null)
        {
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", bearer);
        }

        return request;
    }

    private static HttpRequestMessage Form(Uri address, Dictionary<string, string> fields)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, address) { Content = new FormUrlEncodedContent(fields) };
        ApplyHeaders(request);
        request.Headers.Accept.Clear();
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        return request;
    }

    private static void ApplyHeaders(HttpRequestMessage request)
    {
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/vnd.github+json"));
        request.Headers.UserAgent.Add(new ProductInfoHeaderValue(GitHubOptions.UserAgent, null));
        request.Headers.Add("X-GitHub-Api-Version", "2022-11-28");
    }

    private HttpClient Client() => httpClients.CreateClient(HttpClientName);

    /// <summary>Sends and reads a JSON answer of at most a megabyte. Failures never carry the answer's text.</summary>
    private async Task<JsonDocument> Send(HttpRequestMessage request, CancellationToken cancellationToken, bool byToken = false)
    {
        HttpResponseMessage response;

        try
        {
            response = await Client().SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
        }
        catch (Exception exception) when (exception is HttpRequestException or IOException
            || (exception is TaskCanceledException && !cancellationToken.IsCancellationRequested))
        {
            throw new GitHostException(GitHostFailure.Unavailable, Unreachable, exception);
        }

        using (response)
        {
            if (Failure(response.StatusCode, byToken) is { } failure)
            {
                throw failure;
            }

            return await Read(response, cancellationToken);
        }
    }

    private static GitHostException? Failure(HttpStatusCode status, bool byToken) => (int)status switch
    {
        >= 200 and < 300 => null,
        401 or 403 or 404 when byToken => new GitHostException(
            GitHostFailure.Refused,
            "GitHub did not accept that token. It may be wrong, expired or revoked, or may not reach what was asked for."),
        401 or 403 or 404 => new GitHostException(
            GitHostFailure.Refused,
            "GitHub refused. The app may have been removed from this account, or no longer reaches that repository."),
        422 => new GitHostException(
            GitHostFailure.Refused,
            "GitHub refused the repositories or access asked for. Check that the app reaches each repository and has the permissions the self-hosting guide lists."),
        429 or >= 500 => new GitHostException(GitHostFailure.Unavailable, Unreachable),
        _ => new GitHostException(GitHostFailure.Refused, "GitHub refused the request."),
    };

    private static async Task<JsonDocument> Read(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.Content.Headers.ContentLength > MaxAnswerBytes)
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable);
        }

        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken);
        using var buffer = new MemoryStream();
        var chunk = new byte[16 * 1024];
        int read;

        while ((read = await stream.ReadAsync(chunk, cancellationToken)) > 0)
        {
            if (buffer.Length + read > MaxAnswerBytes)
            {
                throw new GitHostException(GitHostFailure.Malformed, Unreadable);
            }

            await buffer.WriteAsync(chunk.AsMemory(0, read), cancellationToken);
        }

        try
        {
            return JsonDocument.Parse(buffer.ToArray());
        }
        catch (JsonException exception)
        {
            throw new GitHostException(GitHostFailure.Malformed, Unreadable, exception);
        }
    }

    private static string? Text(JsonElement element, string name) =>
        element.ValueKind is JsonValueKind.Object && element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    private static int? Number(JsonElement element, string name) =>
        element.ValueKind is JsonValueKind.Object && element.TryGetProperty(name, out var value) && value.TryGetInt32(out var number)
            ? number
            : null;

    #endregion
}
