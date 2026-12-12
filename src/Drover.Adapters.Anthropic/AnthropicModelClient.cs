namespace Drover.Adapters.Anthropic;

/// <summary>Builds the Anthropic Messages transport without exposing vendor types to another adapter.</summary>
public static class AnthropicModelClient
{
    #region Public Methods

    public static IModelChatClient Create(
        IHttpClientFactory httpClients,
        string httpClientName,
        Uri address,
        string credential,
        string modelId,
        ModelSettings settings,
        ModelCapabilities knownCapabilities,
        Func<DelegatingHandler> requestHeaders)
        => new AnthropicChatClient(
            httpClients,
            httpClientName,
            new AnthropicDestination(address, credential),
            DiscoveryLimits.Default,
            modelId,
            settings,
            new ModelInfo(modelId, modelId, knownCapabilities, []),
            requestHeaders);

    #endregion
}
