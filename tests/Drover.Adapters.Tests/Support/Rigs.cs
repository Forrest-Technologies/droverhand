namespace Drover.Adapters.Tests.Support;

/// <summary>An adapter wired to a fixture, with the handler kept so the test can inspect what was sent.</summary>
public sealed record Rig(ProviderUnderTest Subject, RecordedHandler Handler);

public static class VeniceRig
{
    #region Public Methods

    public const string ModelId = "kimi-k3";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("venice", fixtureName));
        var provider = ProviderBuilders.Venice(new FixtureHttpClientFactory(handler));
        var connection = new ModelEndpoint(VeniceProvider.ConnectionKind, VeniceProvider.BaseAddress);

        return new Rig(new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire), handler);
    }

    #endregion
}

public static class CopilotRig
{
    #region Public Methods

    public const string ModelId = "gpt-4.1";

    public static Rig Start(string fixtureName)
    {
        var folder = fixtureName is ConformanceScenarios.ListModels or ConformanceScenarios.TestConnection
            ? "copilot"
            : "openai-compatible";
        var handler = new RecordedHandler(RecordedFixture.Load(folder, fixtureName));
        var clients = new FixtureHttpClientFactory(handler);
        var provider = new CopilotPlanProvider(clients, new SettableOptions<CopilotPlanOptions>(new CopilotPlanOptions()));
        var connection = new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, provider.FixedAddress!);

        return new Rig(new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire), handler);
    }

    #endregion
}

public static class CompatibleRig
{
    #region Public Methods

    public const string ModelId = "local-model";

    public static readonly Uri Address = new("https://models.example.test/v1");

    public static Rig Start(string fixtureName, Uri? address = null)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("openai-compatible", fixtureName));
        var provider = new OpenAICompatibleProvider(new FixtureHttpClientFactory(handler));
        var connection = new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, address ?? Address);

        return new Rig(new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire), handler);
    }

    #endregion
}

public static class OpenRouterRig
{
    #region Public Methods

    public const string ModelId = "local-model";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("openrouter_signin", fixtureName));
        var settings = new ChangingOptions<OpenRouterSignInOptions>(new OpenRouterSignInOptions());
        var provider = new OpenRouterProvider(new FixtureHttpClientFactory(handler), settings);
        var connection = new ModelEndpoint(OpenRouterProvider.ConnectionKind, settings.CurrentValue.ApiAddress);

        return new Rig(new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire), handler);
    }

    #endregion
}

public static class OpenAIPlanRig
{
    #region Public Methods

    public const string ModelId = "gpt-test-reasoner";

    /// <summary>A plan connection on the default settings, wired to a fixture under Fixtures/openai-plan.</summary>
    public static Rig Start(string fixtureName) => Start(fixtureName, new SettableOptions<OpenAIPlanOptions>(new()));

    public static Rig Start(string fixtureName, IOptionsMonitor<OpenAIPlanOptions> options)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("openai-plan", fixtureName));
        var provider = new OpenAIPlanProvider(new FixtureHttpClientFactory(handler), options);
        var connection = new ModelEndpoint(OpenAIPlanProvider.ConnectionKind, options.CurrentValue.ApiAddress);
        var subject = new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire) { Wire = PlanWire.Instance };

        return new Rig(subject, handler);
    }

    #endregion
}

public static class OpenAIResponsesRig
{
    #region Public Methods

    public const string ModelId = "gpt-test-reasoner";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("openai-responses", fixtureName));
        var provider = new OpenAIProvider(new FixtureHttpClientFactory(handler));
        var connection = new ModelEndpoint(OpenAIProvider.ConnectionKind, OpenAIProvider.BaseAddress);
        var subject = new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire) { Wire = ResponsesWire.Instance };

        return new Rig(subject, handler);
    }

    #endregion
}

public static class AnthropicRig
{
    #region Public Methods

    public const string ModelId = "claude-test-model";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("anthropic", fixtureName));
        var provider = new AnthropicProvider(new FixtureHttpClientFactory(handler));
        var connection = new ModelEndpoint(AnthropicProvider.ConnectionKind, AnthropicProvider.BaseAddress);
        var subject = new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire) { Wire = AnthropicWire.Instance };

        return new Rig(subject, handler);
    }

    #endregion
}

public static class PoeRig
{
    #region Public Methods

    public const string ModelId = "local-model";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("poe_signin", fixtureName));
        var settings = new ChangingOptions<PoeSignInOptions>(new PoeSignInOptions { ClientId = PoeSignInRig.TestClientId });
        var provider = new PoeProvider(new FixtureHttpClientFactory(handler), settings);
        var connection = new ModelEndpoint(PoeProvider.ConnectionKind, settings.CurrentValue.ApiAddress);

        return new Rig(new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire), handler);
    }

    #endregion
}

public static class XaiPlanRig
{
    #region Public Methods

    public const string ModelId = "gpt-test-reasoner";

    public static Rig Start(string fixtureName)
    {
        var handler = new RecordedHandler(RecordedFixture.Load("xai_signin", fixtureName));
        var settings = new ChangingOptions<XaiPlanOptions>(new XaiPlanOptions());
        var provider = new XaiPlanProvider(new FixtureHttpClientFactory(handler), settings);
        var connection = new ModelEndpoint(XaiPlanProvider.ConnectionKind, settings.CurrentValue.ApiAddress);
        var subject = new ProviderUnderTest(provider, connection, TestKeys.Generate(), ModelId, handler.Wire) { Wire = ResponsesWire.Instance };

        return new Rig(subject, handler);
    }

    #endregion
}
