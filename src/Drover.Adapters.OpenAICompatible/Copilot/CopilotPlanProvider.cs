namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Copilot as a named provider. Each person signs in with the operator's GitHub app; there is no key and no address
/// to paste. The short-lived Copilot bearer from the token exchange goes to the account-specific API endpoint in the
/// sign-in details. When the model list cannot be read, the failure is reported in plain words.
/// </summary>
public sealed class CopilotPlanProvider(
    IHttpClientFactory httpClients,
    IOptionsMonitor<CopilotPlanOptions> options) : IModelClientProvider
{
    #region Private Fields

    public const string HttpClientName = "drover-copilot";

    #endregion

    #region Properties

    public string Kind => ModelConnectionKinds.CopilotSignIn;

    public Uri? FixedAddress => CopilotApiAddress.WithTrailingSlash(Settings().ApiAddress);

    /// <summary>Read for each request, so a changed return address in the settings needs no restart.</summary>
    public ModelProviderDescriptor Descriptor => new(
        ModelConnectionKinds.CopilotSignIn,
        "GitHub Copilot",
        ModelKeyRule.Required,
        ModelAddressRule.Fixed,
        AddressHint: null,
        KeyHint: null,
        ReportsCapabilities: true,
        SignInName: "GitHub Copilot",
        UsagePage: Settings().UsagePage,
        SignInReturn: Settings().RedirectUri);

    #endregion

    #region Interface Implementations

    public IModelChatClient CreateChatClient(ModelEndpoint connection, string? apiKey, string modelId, ModelSettings settings)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        var transport = CopilotProtocol.Select(modelId) switch
        {
            CopilotProtocolKind.AnthropicMessages => AnthropicModelClient.Create(
                httpClients,
                HttpClientName,
                Destination(connection),
                apiKey,
                modelId,
                settings,
                CopilotProtocol.AnthropicCapabilities(),
                static () => new CopilotHttpHeadersHandler()),
            CopilotProtocolKind.Responses => new ResponsesChatClient(
                httpClients.CreateClient(HttpClientName),
                new ResponsesDestination(Destination(connection), apiKey, new Dictionary<string, string>()),
                modelId,
                settings,
                ResponsesRules.Key,
                CopilotRequestHeaders.Instance),
            _ => new ProtocolChatClient(
                httpClients.CreateClient(HttpClientName),
                new ModelEndpoint(Kind, Destination(connection)),
                apiKey,
                modelId,
                settings,
                false,
                CopilotRequestHeaders.Instance),
        };

        return new CopilotChatClient(transport);
    }

    public Task<IReadOnlyList<ModelInfo>> ListModels(
        ModelEndpoint connection,
        string? apiKey,
        CancellationToken cancellation)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        return ReadModels(connection, apiKey, cancellation);
    }

    public async Task<ConnectionTestResult> TestConnection(
        ModelEndpoint connection,
        string? apiKey,
        CancellationToken cancellation)
    {
        try
        {
            var models = await ListModels(connection, apiKey, cancellation);
            return ConnectionTestResult.Ok($"Connected. Copilot lists {models.Count} models. Usage bills the signed-in Copilot plan.");
        }
        catch (ModelProviderException failure)
        {
            return ConnectionTestResult.Failed(failure.Failure, failure.Message);
        }
    }

    #endregion

    #region Model Listing

    private async Task<IReadOnlyList<ModelInfo>> ReadModels(
        ModelEndpoint connection,
        string apiKey,
        CancellationToken cancellation)
    {
        var address = Destination(connection);
        using var request = new HttpRequestMessage(HttpMethod.Get, new Uri(address, "models"));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);
        request.Headers.Accept.ParseAdd("application/json");
        CopilotRequestHeaders.Apply(request);

        try
        {
            using var response = await httpClients.CreateClient(HttpClientName)
                .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);

            if (!response.IsSuccessStatusCode)
            {
                var retryAfter = ProtocolFailureMapping.ParseRetryAfter(
                    response.Headers.TryGetValues("Retry-After", out var values) ? values.FirstOrDefault() : null,
                    DateTimeOffset.UtcNow);
                throw ModelProviderException.FromStatus((int)response.StatusCode, retryAfter);
            }

            using var document = await BoundedResponse.ReadJson(response.Content, connection.Limits.MaxBytes, "model list", cancellation);
            var individual = address.Host.Equals("api.individual.githubcopilot.com", StringComparison.OrdinalIgnoreCase);
            return CopilotCatalog.Parse(document.RootElement, individual);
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

    private static Uri Destination(ModelEndpoint connection) =>
        connection.SignInDetails.GetValueOrDefault(CopilotPlanSignIn.ApiAddressDetail) is { Length: > 0 } value
            && Uri.TryCreate(value, UriKind.Absolute, out var address)
            && address.Scheme == Uri.UriSchemeHttps
            && address.UserInfo.Length == 0
                ? CopilotApiAddress.WithTrailingSlash(address)
                : CopilotApiAddress.WithTrailingSlash(connection.BaseAddress);

    private CopilotPlanOptions Settings() => CopilotPlanOptions.Validated(options.CurrentValue);

    #endregion
}
