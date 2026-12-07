namespace Drover.Adapters.Venice;

/// <summary>
/// Venice as a named provider. The address is fixed and only an inference key is needed.
/// Model discovery needs no key, so the model picker works before the key is saved.
/// </summary>
public sealed class VeniceProvider(
    IHttpClientFactory httpClients,
    CompatibleChatClientBuilder createCompatibleClient,
    CompatibleImageGenerator generateCompatibleImage,
    ILogger<VeniceProvider> logger) : IModelClientProvider, IModelImageGenerator
{
    #region Private Fields

    public const string ConnectionKind = "venice";

    public const string HttpClientName = "drover-venice";

    public static readonly Uri BaseAddress = new("https://api.venice.ai/api/v1/");

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public Uri? FixedAddress => BaseAddress;

    public ModelProviderDescriptor Descriptor { get; } = new(
        ConnectionKind,
        "Venice",
        ModelKeyRule.Required,
        ModelAddressRule.Fixed,
        AddressHint: null,
        KeyHint: "Made in your Venice account, under API keys.",
        ReportsCapabilities: true);

    #endregion

    #region Interface Implementations

    public IModelChatClient CreateChatClient(ModelEndpoint connection, string? apiKey, string modelId, ModelSettings settings)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        return new VeniceChatClient(createCompatibleClient(new ModelEndpoint(ConnectionKind, BaseAddress), apiKey, modelId), modelId, settings);
    }

    public async Task<ModelImageResult> Generate(
        ModelEndpoint connection,
        string? apiKey,
        ModelImageRequest request,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        using var models = await Get("models?type=image", null, connection.Limits, cancellationToken);
        VeniceImageModel imageModel;

        try
        {
            imageModel = VeniceImageCatalog.Find(models.RootElement, request.Model)
                ?? throw ModelProviderException.FromRefusal("The requested image model is not in the provider's current image catalog.");
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var generated = await generateCompatibleImage(
            new ModelEndpoint(ConnectionKind, BaseAddress),
            apiKey,
            request,
            cancellationToken);
        return generated with
        {
            Usage = generated.Usage with
            {
                Cost = generated.Usage.Cost ?? imageModel.FlatUsd,
                Currency = generated.Usage.Cost is null && imageModel.FlatUsd is not null
                    ? "USD"
                    : generated.Usage.Currency,
            },
        };
    }

    public async Task<IReadOnlyList<ModelInfo>> ListModels(
        ModelEndpoint connection,
        string? apiKey,
        CancellationToken cancellation)
    {
        using var models = await Get("models?type=text", null, connection.Limits, cancellation);
        using var images = await Get("models?type=image", null, connection.Limits, cancellation);

        // The trait list only adds the provider's picks. The models are usable without it.
        using var traits = await TryGetTraits(connection.Limits, cancellation);

        try
        {
            return [.. VeniceModelCatalog.Parse(models.RootElement, traits?.RootElement)
                .Concat(VeniceModelCatalog.Parse(images.RootElement, null)).DistinctBy(model => model.Id)];
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException or KeyNotFoundException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
    }

    public async Task<ConnectionTestResult> TestConnection(
        ModelEndpoint connection,
        string? apiKey,
        CancellationToken cancellation)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            return ConnectionTestResult.Failed(ModelFailure.InvalidKey, "Paste a Venice inference key to finish setup.");
        }

        try
        {
            using var limits = await Get("api_keys/rate_limits", apiKey, connection.Limits, cancellation);

            return ReadKeyStatus(limits.RootElement);
        }
        catch (ModelProviderException failure)
        {
            return ConnectionTestResult.Failed(failure.Failure, failure.Message);
        }
    }

    #endregion

    #region Private Methods

    private static ConnectionTestResult ReadKeyStatus(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object
            || !root.TryGetProperty("data", out var data)
            || data.ValueKind != JsonValueKind.Object)
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        if (data.TryGetProperty("accessPermitted", out var permitted) && permitted.ValueKind == JsonValueKind.False)
        {
            return ConnectionTestResult.Failed(
                ModelFailure.Rejected,
                "Venice accepted the key, but it is not allowed to run models. Check the key in your Venice settings.");
        }

        var balances = data.TryGetProperty("balances", out var found) && found.ValueKind == JsonValueKind.Object
            ? ReadBalances(found)
            : [];

        return ConnectionTestResult.Ok("Connected to Venice.", balances);
    }

    /// <summary>A balance that is not a number Drover can hold is left out rather than failing the test.</summary>
    private static List<ModelBalance> ReadBalances(JsonElement balances)
    {
        List<ModelBalance> read = [];

        foreach (var balance in balances.EnumerateObject())
        {
            if (balance.Value.ValueKind == JsonValueKind.Number && balance.Value.TryGetDecimal(out var amount))
            {
                read.Add(new ModelBalance(balance.Name.ToLowerInvariant(), amount));
            }
        }

        return read;
    }

    private async Task<JsonDocument?> TryGetTraits(DiscoveryLimits limits, CancellationToken cancellation)
    {
        try
        {
            return await Get("models/traits?type=text", null, limits, cancellation);
        }
        catch (ModelProviderException failure)
        {
            logger.LogWarning("Optional Venice model traits unavailable with {Failure}", failure.Failure);
            return null;
        }
    }

    private async Task<JsonDocument> Get(string path, string? apiKey, DiscoveryLimits limits, CancellationToken cancellation)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, new Uri(BaseAddress, path));

        if (!string.IsNullOrEmpty(apiKey))
        {
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);
        }

        try
        {
            using var response = await httpClients.CreateClient(HttpClientName).SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);

            if (!response.IsSuccessStatusCode)
            {
                throw ModelProviderException.FromStatus((int)response.StatusCode, ReadWait(response));
            }

            return await BoundedResponse.ReadJson(response.Content, limits.MaxBytes, "answer", cancellation);
        }
        catch (JsonException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (VeniceChatClient.TryMap(exception, out var mapped))
        {
            throw mapped;
        }
    }

    private static TimeSpan? ReadWait(HttpResponseMessage response) =>
        VeniceHeaders.WaitUntilReset(
            name => response.Headers.TryGetValues(name, out var values) ? values.FirstOrDefault() : null,
            DateTimeOffset.UtcNow);

    #endregion
}
