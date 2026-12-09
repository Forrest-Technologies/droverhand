namespace Drover.Adapters.Anthropic;

/// <summary>
/// The Claude plan as a model: each call is one turn of the provider's own command line tool in the Claude runner,
/// in the calling person's profile. The key is the profile's random id, never a Claude credential. The tool acts only
/// as the model: it is given no tools of its own, and the tools a bot may use are listed to it but run in DroverHand,
/// under DroverHand's grants, approvals and rules. The models offered are the operator's list
/// (<see cref="ClaudeRunnerOptions.Models"/>), because the tool lists none.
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

    public Task<IReadOnlyList<ModelInfo>> ListModels(ModelEndpoint connection, string? apiKey, CancellationToken cancellation)
    {
        Profile(connection, apiKey);
        var configured = options.CurrentValue.Models.Where(model => !string.IsNullOrWhiteSpace(model)).Select(model => model.Trim()).ToList();
        IReadOnlyList<ModelInfo> models = [.. (configured.Count > 0 ? configured : ClaudeRunnerOptions.DefaultModels).Distinct(StringComparer.Ordinal).Select(Describe)];
        return Task.FromResult(models);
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

    private static ModelInfo Describe(string model) => new(
        model,
        model switch
        {
            "sonnet" => "Claude Sonnet",
            "opus" => "Claude Opus",
            "haiku" => "Claude Haiku",
            _ => model,
        },
        new ModelCapabilities { ToolCalling = true, Streaming = true, Vision = true },
        []);

    #endregion
}
