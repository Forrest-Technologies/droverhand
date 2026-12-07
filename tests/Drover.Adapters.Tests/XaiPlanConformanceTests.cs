namespace Drover.Adapters.Tests;

/// <summary>
/// xAI on its Responses API through the shared suite, with the access token a plan sign-in made. Its model list says
/// nothing about a model, so every model claims structured output and reasoning. Whether a plan token is accepted at
/// the inference address is unconfirmed and is left to <see cref="XaiPlanLiveTests"/>.
/// </summary>
public sealed class XaiPlanConformanceTests : ModelProviderConformance
{
    #region Public Methods

    protected override ConformanceClaims Claims => new(StructuredOutput: true, ReasoningText: true, ProtectedReasoning: true, CachedUsage: true);

    protected override ProviderUnderTest Start(string scenario) => XaiPlanRig.Start(scenario).Subject;

    #endregion

    #region Wire

    [Fact]
    public async Task A_run_calls_the_fixed_address_with_the_persons_token()
    {
        var rig = XaiPlanRig.Start("plain_reply");
        var client = rig.Subject.Provider.CreateChatClient(
            new ModelEndpoint(XaiPlanProvider.ConnectionKind, new Uri("https://elsewhere.example.test/v1")),
            rig.Subject.ApiKey,
            XaiPlanRig.ModelId,
            new ModelSettings());

        await client.Ask("Hi");

        var sent = rig.Handler.Requests.Should().ContainSingle().Subject;
        sent.Uri.Host.Should().Be("api.x.ai", "the connection's own address is never used for this kind");
        sent.Uri.AbsolutePath.Should().EndWith("/responses");
        sent.Headers["Authorization"].Should().Be($"Bearer {rig.Subject.ApiKey}");
    }

    [Theory]
    [InlineData(HttpStatusCode.Unauthorized, 401)]
    [InlineData(HttpStatusCode.Forbidden, 403)]
    public async Task A_refused_call_carries_the_status_so_a_401_can_be_told_from_a_403(HttpStatusCode answer, int status)
    {
        var handler = new ScriptedHandler((_, _, _) => Task.FromResult(ScriptedHandler.Json(answer, """{"error":{"message":"no"}}""")));
        var provider = new XaiPlanProvider(new FixtureHttpClientFactory(handler), new ChangingOptions<XaiPlanOptions>(new XaiPlanOptions()));
        var client = provider.CreateChatClient(new ModelEndpoint(XaiPlanProvider.ConnectionKind, new Uri("https://api.x.ai/v1/")), TestKeys.Generate(), XaiPlanRig.ModelId, new ModelSettings());

        var asking = () => client.Ask("Hi");

        var failure = (await asking.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.InvalidKey);
        failure.HttpStatus.Should().Be(status);
    }

    [Fact]
    public async Task A_voice_named_model_is_listed_for_chat_and_not_for_speech()
    {
        var body = """
            {"object":"list","data":[{"id":"grok-voice-1","object":"model"},{"id":"whisper-1","object":"model"}]}
            """;
        var handler = new ScriptedHandler((_, _, _) => Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, body)));
        var provider = new XaiPlanProvider(new FixtureHttpClientFactory(handler), new ChangingOptions<XaiPlanOptions>(new XaiPlanOptions()));

        var models = await provider.ListModels(
            new ModelEndpoint(XaiPlanProvider.ConnectionKind, new Uri("https://api.x.ai/v1/")),
            TestKeys.Generate(),
            TestContext.Current.CancellationToken);

        models.Select(model => model.Id).Should().Equal("grok-voice-1", "whisper-1");
        models.Should().OnlyContain(model => model.Capabilities.ToolCalling
            && !model.Capabilities.SpeechToText
            && !model.Capabilities.TextToSpeech
            && !model.Capabilities.RealtimeVoice);
    }

    [Fact]
    public async Task A_call_with_no_key_is_refused_before_anything_is_sent()
    {
        var rig = XaiPlanRig.Start("plain_reply");

        var creating = () => rig.Subject.Provider.CreateChatClient(rig.Subject.Connection, null, XaiPlanRig.ModelId, new ModelSettings());

        creating.Should().Throw<ModelProviderException>().Which.Failure.Should().Be(ModelFailure.InvalidKey);
        rig.Handler.Requests.Should().BeEmpty();
        await Task.CompletedTask;
    }

    [Fact]
    public async Task The_kind_asks_for_no_address_and_its_address_follows_the_setting()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("xai_signin", "plain_reply"));
        var settings = new ChangingOptions<XaiPlanOptions>(new XaiPlanOptions());
        var provider = new XaiPlanProvider(new FixtureHttpClientFactory(handler), settings);
        var connection = new ModelEndpoint(XaiPlanProvider.ConnectionKind, new Uri("https://elsewhere.example.test/v1"));
        var key = TestKeys.Generate();

        provider.Descriptor.DisplayName.Should().Be("Grok plan");
        provider.Descriptor.KeyRule.Should().Be(ModelKeyRule.Required);
        provider.Descriptor.AddressRule.Should().Be(ModelAddressRule.Fixed);
        provider.Descriptor.SignInReturn.Should().BeNull();
        provider.FixedAddress.Should().Be(new Uri("https://api.x.ai/v1/"));

        await provider.CreateChatClient(connection, key, XaiPlanRig.ModelId, new ModelSettings()).Ask("Hi");
        settings.CurrentValue = new XaiPlanOptions { ApiAddress = new Uri("https://api.example.test/v1/") };
        await provider.CreateChatClient(connection, key, XaiPlanRig.ModelId, new ModelSettings()).Ask("Hi");

        provider.FixedAddress.Should().Be(new Uri("https://api.example.test/v1/"));
        handler.Requests[0].Uri.Host.Should().Be("api.x.ai");
        handler.Requests[1].Uri.Host.Should().Be("api.example.test");
    }

    #endregion
}
