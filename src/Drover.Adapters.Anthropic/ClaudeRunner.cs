namespace Drover.Adapters.Anthropic;

/// <summary>
/// The server's side of the Claude runner's HTTP surface. Every request carries the shared secret; a profile is named
/// only by the random id the runner made for it. Nothing sent or read here is a Claude credential: the person's
/// sign-in lives in the runner, in the tool's own configuration, and never reaches the server.
/// </summary>
internal sealed partial class ClaudeRunner(IHttpClientFactory httpClients, ClaudeRunnerOptions settings)
{
    #region Private Fields

    public const string HttpClientName = ClaudeCodeProvider.RunnerClientName;

    public const string Missing =
        $"The Claude plan needs the Claude runner, and this server has none set up. Set {ClaudeRunnerOptions.AddressSetting} and the runner's secret, as docs/self-hosting.md describes.";

    public const string NotReached =
        $"The Claude runner could not be reached. Check that it is running and that {ClaudeRunnerOptions.AddressSetting} points to it.";

    public const string SecretRefused =
        "The Claude runner refused this server's secret. Give the server the same secret the runner was started with.";

    /// <summary>The most a short answer from the runner may hold.</summary>
    private const int MostAnswerBytes = 64 * 1024;

    #endregion

    #region Properties

    /// <summary>True when the runner has an absolute http or https address and a secret. Any other address is no address.</summary>
    public bool IsConfigured => Address is not null && settings.ReadSecret() is not null;

    private Uri? Address =>
        settings.Address is { IsAbsoluteUri: true } address && (address.Scheme == Uri.UriSchemeHttp || address.Scheme == Uri.UriSchemeHttps)
            ? address
            : null;

    #endregion

    #region Public Methods

    /// <summary>True for an id the runner could have made: 32 lowercase hexadecimal characters.</summary>
    public static bool IsProfile(string? id) => id is not null && ProfilePattern().IsMatch(id);

    /// <summary>
    /// Sends one request. A runner that is not set up, cannot be reached, or refuses the secret is a
    /// <see cref="ModelProviderException"/> in plain words; any other answer is the caller's to read.
    /// </summary>
    public async Task<HttpResponseMessage> Send(HttpMethod method, string path, JsonObject? body, bool streamed, CancellationToken cancellation)
    {
        if (Address is not { } address || settings.ReadSecret() is not { } secret)
        {
            throw new ModelProviderException(ModelFailure.Unreachable, Missing);
        }

        using var request = new HttpRequestMessage(method, new Uri(address, path));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", secret);

        if (body is not null)
        {
            request.Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json");
        }

        HttpResponseMessage response;

        try
        {
            response = await httpClients.CreateClient(HttpClientName).SendAsync(
                request,
                streamed ? HttpCompletionOption.ResponseHeadersRead : HttpCompletionOption.ResponseContentRead,
                cancellation);
        }
        catch (HttpRequestException)
        {
            throw new ModelProviderException(ModelFailure.Unreachable, NotReached);
        }
        catch (TaskCanceledException) when (!cancellation.IsCancellationRequested)
        {
            throw ModelProviderException.FromTimeout();
        }

        if (response.StatusCode == HttpStatusCode.Unauthorized)
        {
            response.Dispose();
            throw new ModelProviderException(ModelFailure.Unreachable, SecretRefused);
        }

        return response;
    }

    /// <summary>A short JSON answer, or null when it is not an object or is longer than any the runner sends. Text that is not JSON is malformed.</summary>
    public static async Task<JsonObject?> ReadObject(HttpResponseMessage response, CancellationToken cancellation)
    {
        var bytes = await response.Content.ReadAsByteArrayAsync(cancellation);

        if (bytes.Length > MostAnswerBytes)
        {
            return null;
        }

        try
        {
            return JsonNode.Parse(bytes) as JsonObject;
        }
        catch (JsonException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
    }

    #endregion

    #region Private Methods

    [GeneratedRegex(@"^[0-9a-f]{32}\z", RegexOptions.CultureInvariant)]
    private static partial Regex ProfilePattern();

    #endregion
}
