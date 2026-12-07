namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// Poe with the key a person's own sign-in made (<see cref="PoeSignIn"/>). The key is the person's credential, so the
/// engine hands it in as the <c>apiKey</c> of the call: nothing here reads a stored key. Calls go to the kind's
/// address on the chat completions protocol. The model list's <c>pricing</c> is kept, in US dollars per million
/// tokens, and speech marks are not, because this provider does not speak. The address is the kind's setting, never
/// the connection's.
/// </summary>
public sealed class PoeProvider(IHttpClientFactory httpClients, IOptionsMonitor<PoeSignInOptions> options) : IModelClientProvider
{
    #region Private Fields

    public const string ConnectionKind = PoeSignIn.ConnectionKind;

    public const string HttpClientName = "drover-poe";

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public Uri? FixedAddress => options.CurrentValue.ApiAddress;

    public ModelProviderDescriptor Descriptor => new(
        ConnectionKind,
        "Poe",
        ModelKeyRule.Required,
        ModelAddressRule.Fixed,
        AddressHint: null,
        KeyHint: null,
        ReportsCapabilities: false,
        SignInName: "Poe",
        SignInReturn: options.CurrentValue.RedirectUri);

    #endregion

    #region Interface Implementations

    public IModelChatClient CreateChatClient(ModelEndpoint connection, string? apiKey, string modelId, ModelSettings settings)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        return new ProtocolChatClient(httpClients.CreateClient(HttpClientName), Endpoint(connection), apiKey, modelId, settings, false);
    }

    public async Task<IReadOnlyList<ModelInfo>> ListModels(ModelEndpoint connection, string? apiKey, CancellationToken cancellation) =>
        await ReadModels(connection, apiKey, cancellation) ?? throw ModelProviderException.FromStatus((int)HttpStatusCode.NotFound);

    public async Task<ConnectionTestResult> TestConnection(ModelEndpoint connection, string? apiKey, CancellationToken cancellation)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            return ConnectionTestResult.Failed(ModelFailure.InvalidKey, "Sign in to Poe to finish setup.");
        }

        try
        {
            await ReadIds(connection, apiKey, cancellation);

            return ConnectionTestResult.Ok("Connected to Poe.");
        }
        catch (ModelProviderException failure)
        {
            return ConnectionTestResult.Failed(failure.Failure, failure.Message);
        }
    }

    #endregion

    #region Private Methods

    private ModelEndpoint Endpoint(ModelEndpoint connection) => connection with { BaseAddress = options.CurrentValue.ApiAddress };

    private async Task<List<string>> ReadIds(ModelEndpoint connection, string? apiKey, CancellationToken cancellation) =>
        await ProtocolModelList.ReadIds(httpClients.CreateClient(HttpClientName), options.CurrentValue.ApiAddress, apiKey, connection.Limits, cancellation)
            ?? throw ModelProviderException.FromStatus((int)HttpStatusCode.NotFound);

    private Task<List<ModelInfo>?> ReadModels(ModelEndpoint connection, string? apiKey, CancellationToken cancellation) =>
        ProtocolModelList.Read(
            httpClients.CreateClient(HttpClientName),
            options.CurrentValue.ApiAddress,
            apiKey,
            connection.Limits,
            ReadPriced,
            cancellation);

    /// <summary>The list entry, with its price, and with no speech mark. This provider does not speak.</summary>
    private static ModelInfo? ReadPriced(JsonElement entry)
    {
        if (PublishedModelFacts.Read(entry) is not { } model)
        {
            return null;
        }

        return model with
        {
            Capabilities = model.Capabilities with
            {
                SpeechToText = false,
                TextToSpeech = false,
                RealtimeVoice = false,
            },
        };
    }

    #endregion
}
