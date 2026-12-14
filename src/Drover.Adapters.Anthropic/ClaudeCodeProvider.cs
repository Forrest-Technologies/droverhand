namespace Drover.Adapters.Anthropic;

/// <summary>
/// The Claude plan as a model: each call is one turn of the provider's own command line tool in the Claude runner,
/// in the calling person's profile. The key is the profile's random id, never a Claude credential. The tool acts only
/// as the model: it is given no tools of its own, and the tools a bot may use are listed to it but run in DroverHand,
/// under DroverHand's grants, approvals and rules. The models offered are the operator's list
/// (<see cref="ClaudeRunnerOptions.Models"/>) when there is one, otherwise the ones the person's plan offers, as the
/// tool reports them.
/// </summary>
public sealed class ClaudeCodeProvider(
    IHttpClientFactory httpClients,
    IOptionsMonitor<ClaudeRunnerOptions> options,
    TimeProvider time) : IModelClientProvider
{
    #region Private Fields

    /// <summary>The name of the runner's HTTP client, for the server that gives it its handler.</summary>
    public const string RunnerClientName = "drover-claude-runner";

    private const string NoSignIn = "This Claude plan connection has no sign-in key for you. Sign in with your Claude plan.";

    #endregion

    #region Properties

    public string Kind => ClaudeCodeSignIn.ConnectionKind;

    /// <summary>
    /// The key kind's address, as connections of this kind have always had. Calls go to the runner, whose address is
    /// the operator's setting; this only marks that a connection carries no address of its own.
    /// </summary>
    public Uri? FixedAddress => AnthropicProvider.BaseAddress;

    /// <summary>Every call needs the person's sign-in, so the key rule is required; a person never types it.</summary>
    public ModelProviderDescriptor Descriptor => new(
        ClaudeCodeSignIn.ConnectionKind,
        "Claude plan",
        ModelKeyRule.Required,
        ModelAddressRule.Fixed,
        AddressHint: null,
        KeyHint: null,
        ReportsCapabilities: false,
        SignInName: "Claude",
        ChecksCatalogOnly: true);

    #endregion

    #region Interface Implementations

    public IModelChatClient CreateChatClient(ModelEndpoint connection, string? apiKey, string modelId, ModelSettings settings) =>
        new ClaudeCodeChatClient(new ClaudeRunner(httpClients, options.CurrentValue), Profile(connection, apiKey), modelId, settings, time);

    /// <summary>
    /// The operator's list when there is one, otherwise the models the person's plan offers, as the tool reports them
    /// in the runner. A runner that does not know the request (one older than this listing) gives the tool's aliases,
    /// as before. A runner that cannot list them now is a failure, so the catalog keeps the models it had.
    /// </summary>
    public async Task<IReadOnlyList<ModelInfo>> ListModels(ModelEndpoint connection, string? apiKey, CancellationToken cancellation)
    {
        var profile = Profile(connection, apiKey);
        var configured = options.CurrentValue.Models.Where(model => !string.IsNullOrWhiteSpace(model)).Select(model => model.Trim()).ToList();

        if (configured.Count > 0)
        {
            return [.. configured.Distinct(StringComparer.Ordinal).Select(Describe)];
        }

        var runner = new ClaudeRunner(httpClients, options.CurrentValue);
        using var response = await runner.Send(HttpMethod.Get, $"/v1/profiles/{profile}/models", null, false, cancellation);

        if (response.StatusCode == HttpStatusCode.NotFound)
        {
            return [.. ClaudeRunnerOptions.DefaultModels.Select(Describe)];
        }

        if (!response.IsSuccessStatusCode)
        {
            throw ModelProviderException.FromStatus((int)response.StatusCode);
        }

        var answer = await ClaudeRunner.ReadObject(response, cancellation);
        List<ModelInfo> models = [.. (answer?["models"] as JsonArray ?? []).OfType<JsonObject>().Select(Listed).OfType<ModelInfo>().DistinctBy(model => model.Id, StringComparer.Ordinal)];

        return models.Count > 0 ? models : throw ModelProviderException.FromMalformedResponse();
    }

    public async Task<ConnectionTestResult> TestConnection(ModelEndpoint connection, string? apiKey, CancellationToken cancellation)
    {
        try
        {
            var profile = Profile(connection, apiKey);
            var runner = new ClaudeRunner(httpClients, options.CurrentValue);
            using var response = await runner.Send(HttpMethod.Get, $"/v1/profiles/{profile}", null, false, cancellation);

            if (response.StatusCode == HttpStatusCode.NotFound)
            {
                throw SignedOut();
            }

            if (!response.IsSuccessStatusCode)
            {
                throw ModelProviderException.FromStatus((int)response.StatusCode);
            }

            var answer = await ClaudeRunner.ReadObject(response, cancellation);

            return answer?["signedIn"]?.GetValueKind() == JsonValueKind.True
                ? ConnectionTestResult.Ok("Claude Code is signed in to your Claude plan. This check does not send a chat message.")
                : throw SignedOut();
        }
        catch (ModelProviderException failure)
        {
            return ConnectionTestResult.Failed(failure.Failure, failure.Message);
        }
    }

    #endregion

    #region Public Methods

    /// <summary>The sign-in of the person on whose behalf the call is made has ended at the provider, or was removed.</summary>
    public static ModelProviderException SignedOut() =>
        new(ModelFailure.InvalidKey, "Claude Code is no longer signed in for this sign-in key. Sign in with your Claude plan again.")
        {
            HttpStatus = (int)HttpStatusCode.Unauthorized,
        };

    #endregion

    #region Private Methods

    /// <summary>
    /// The profile the key names. A key that is not a profile id, such as a token kept before the runner, or one that
    /// is not the profile the person's sign-in names, is refused before anything is sent, as a rejected key, so the
    /// engine ends that sign-in and asks the person to sign in again.
    /// </summary>
    private static string Profile(ModelEndpoint connection, string? apiKey)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw new ModelProviderException(ModelFailure.InvalidKey, NoSignIn) { HttpStatus = (int)HttpStatusCode.Unauthorized };
        }

        var named = connection.SignInDetails.TryGetValue(ClaudeCodeSignIn.ProfileDetail, out var profile) ? profile : apiKey;

        return ClaudeRunner.IsProfile(apiKey) && named == apiKey ? apiKey : throw SignedOut();
    }

    private static ModelInfo Describe(string model) => Describe(
        model,
        model switch
        {
            "sonnet" => "Claude Sonnet",
            "opus" => "Claude Opus",
            "haiku" => "Claude Haiku",
            _ => model,
        });

    private static ModelInfo Describe(string model, string name) => new(
        model,
        name,
        new ModelCapabilities { ToolCalling = true, Streaming = true, Vision = true },
        []);

    /// <summary>
    /// One model from the runner's list, or null when it is not one. An alias, such as <c>opus</c>, is named for the
    /// model it stands for now and marked as always the newest, so it reads apart from that model's own full name.
    /// </summary>
    private static ModelInfo? Listed(JsonObject entry)
    {
        if (Text(entry["id"]) is not { Length: > 0 and <= 100 } id)
        {
            return null;
        }

        var listed = Text(entry["name"]) is { Length: > 0 and <= 100 } given ? given : id;
        var name = listed.StartsWith("Claude", StringComparison.OrdinalIgnoreCase) ? listed : $"Claude {listed}";

        return Describe(id, Text(entry["resolved"]) is { } resolved && resolved != id ? $"{name} (always the newest)" : name);
    }

    private static string? Text(JsonNode? node) => node?.GetValueKind() == JsonValueKind.String ? node.GetValue<string>() : null;

    #endregion
}
