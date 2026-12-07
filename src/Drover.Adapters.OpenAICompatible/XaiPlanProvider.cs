namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// xAI with the access token a person's own plan sign-in made (<see cref="XaiPlanSignIn"/>). Calls go to the Responses
/// API at the kind's address, with the token as the bearer and no extra header. The model list names models and says
/// nothing else about them, so each starts with the same chat capabilities as an OpenAI key connection. Speech and
/// image generation are not offered. The address is the kind's setting, never the connection's.
/// </summary>
public sealed class XaiPlanProvider(IHttpClientFactory httpClients, IOptionsMonitor<XaiPlanOptions> options) : IModelClientProvider
{
    #region Private Fields

    public const string ConnectionKind = XaiPlanSignIn.ConnectionKind;

    public const string HttpClientName = "drover-xai-plan";

    private static readonly IReadOnlyDictionary<string, string> noHeaders = new Dictionary<string, string>();

    /// <summary>
    /// What every listed model starts with. The list has no type field. Context size and prices stay unknown.
    /// </summary>
    private static readonly ModelCapabilities permissive = new()
    {
        ToolCalling = true,
        Streaming = true,
        Vision = true,
        StructuredOutput = true,
        Reasoning = true,
        ReasoningEfforts = ["low", "medium", "high"],
    };

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public Uri? FixedAddress => options.CurrentValue.ApiAddress;

    public ModelProviderDescriptor Descriptor { get; } = new(
        ConnectionKind,
        "Grok plan",
        ModelKeyRule.Required,
        ModelAddressRule.Fixed,
        AddressHint: null,
        KeyHint: null,
        ReportsCapabilities: false,
        SignInName: "Grok");

    #endregion

    #region Interface Implementations

    public IModelChatClient CreateChatClient(ModelEndpoint connection, string? apiKey, string modelId, ModelSettings settings)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        return new ResponsesChatClient(
            httpClients.CreateClient(HttpClientName),
            new ResponsesDestination(options.CurrentValue.ApiAddress, apiKey, noHeaders),
            modelId,
            settings);
    }

    public async Task<IReadOnlyList<ModelInfo>> ListModels(ModelEndpoint connection, string? apiKey, CancellationToken cancellation) =>
        [.. (await ReadIds(connection, apiKey, cancellation)).Select(id => new ModelInfo(id, id, permissive, []))];

    public async Task<ConnectionTestResult> TestConnection(ModelEndpoint connection, string? apiKey, CancellationToken cancellation)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            return ConnectionTestResult.Failed(ModelFailure.InvalidKey, "Sign in with your Grok plan to finish setup.");
        }

        try
        {
            await ReadIds(connection, apiKey, cancellation);

            return ConnectionTestResult.Ok("Connected to xAI.");
        }
        catch (ModelProviderException failure)
        {
            return ConnectionTestResult.Failed(failure.Failure, failure.Message);
        }
    }

    #endregion

    #region Private Methods

    private async Task<List<string>> ReadIds(ModelEndpoint connection, string? apiKey, CancellationToken cancellation) =>
        await ProtocolModelList.ReadIds(httpClients.CreateClient(HttpClientName), options.CurrentValue.ApiAddress, apiKey, connection.Limits, cancellation)
            ?? throw ModelProviderException.FromStatus((int)HttpStatusCode.NotFound);

    #endregion
}
