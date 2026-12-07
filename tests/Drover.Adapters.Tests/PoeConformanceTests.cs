namespace Drover.Adapters.Tests;

/// <summary>
/// Poe called with the key a sign-in made, through the shared provider suite. It speaks the common chat protocol.
/// A listed price is kept. Speech is not offered.
/// </summary>
public sealed class PoeConformanceTests : ModelProviderConformance
{
    #region Public Methods

    protected override ConformanceClaims Claims => new(StructuredOutput: false, ReasoningText: false, ProtectedReasoning: false, CachedUsage: false);

    protected override ProviderUnderTest Start(string scenario) => PoeRig.Start(scenario).Subject;

    #endregion

    #region Wire

    [Fact]
    public async Task A_run_calls_the_fixed_address_with_the_persons_key()
    {
        var rig = PoeRig.Start("plain_reply");
        var client = rig.Subject.Provider.CreateChatClient(
            new ModelEndpoint(PoeProvider.ConnectionKind, new Uri("https://elsewhere.example.test/v1")),
            rig.Subject.ApiKey,
            PoeRig.ModelId,
            new ModelSettings());

        await client.Ask("Hi");

        var sent = rig.Handler.Requests.Should().ContainSingle().Subject;
        sent.Uri.Host.Should().Be("api.poe.com", "the connection's own address is never used for this kind");
        sent.Uri.AbsolutePath.Should().EndWith("/chat/completions");
        sent.Headers["Authorization"].Should().Be($"Bearer {rig.Subject.ApiKey}");
    }

    [Theory]
    [InlineData(HttpStatusCode.Unauthorized, 401)]
    [InlineData(HttpStatusCode.Forbidden, 403)]
    public async Task A_refused_call_carries_the_status_so_a_401_can_be_told_from_a_403(HttpStatusCode answer, int status)
    {
        var handler = new ScriptedHandler((_, _, _) => Task.FromResult(ScriptedHandler.Json(answer, """{"error":{"message":"no"}}""")));
        var provider = new PoeProvider(new FixtureHttpClientFactory(handler), new ChangingOptions<PoeSignInOptions>(new PoeSignInOptions()));
        var client = provider.CreateChatClient(new ModelEndpoint(PoeProvider.ConnectionKind, new Uri("https://api.poe.com/v1/")), TestKeys.Generate(), PoeRig.ModelId, new ModelSettings());

        var asking = () => client.Ask("Hi");

        var failure = (await asking.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.InvalidKey);
        failure.HttpStatus.Should().Be(status);
    }

    [Fact]
    public async Task A_listed_model_keeps_the_catalog_price_and_no_speech_mark()
    {
        var body = """
            {"object":"list","data":[{"id":"local-model","pricing":{"prompt":"0.000002","completion":"0.000006"}}]}
            """;
        var handler = new ScriptedHandler((_, _, _) => Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, body)));
        var provider = new PoeProvider(new FixtureHttpClientFactory(handler), new ChangingOptions<PoeSignInOptions>(new PoeSignInOptions()));

        var models = await provider.ListModels(
            new ModelEndpoint(PoeProvider.ConnectionKind, new Uri("https://api.poe.com/v1/")),
            TestKeys.Generate(),
            TestContext.Current.CancellationToken);

        var model = models.Should().ContainSingle().Subject;
        model.Pricing.InputPerMillion.Should().Be(2m);
        model.Pricing.OutputPerMillion.Should().Be(6m);
        model.Capabilities.SpeechToText.Should().BeFalse();
        model.Capabilities.TextToSpeech.Should().BeFalse();
        model.Capabilities.RealtimeVoice.Should().BeFalse();
    }

    [Fact]
    public async Task A_call_with_no_key_is_refused_before_anything_is_sent()
    {
        var rig = PoeRig.Start("plain_reply");

        var creating = () => rig.Subject.Provider.CreateChatClient(rig.Subject.Connection, null, PoeRig.ModelId, new ModelSettings());

        creating.Should().Throw<ModelProviderException>().Which.Failure.Should().Be(ModelFailure.InvalidKey);
        rig.Handler.Requests.Should().BeEmpty();
        await Task.CompletedTask;
    }

    [Fact]
    public async Task The_kind_asks_for_no_address_and_its_address_follows_the_setting()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("poe_signin", "plain_reply"));
        var settings = new ChangingOptions<PoeSignInOptions>(new PoeSignInOptions());
        var provider = new PoeProvider(new FixtureHttpClientFactory(handler), settings);
        var connection = new ModelEndpoint(PoeProvider.ConnectionKind, new Uri("https://elsewhere.example.test/v1"));
        var key = TestKeys.Generate();

        provider.Descriptor.KeyRule.Should().Be(ModelKeyRule.Required, "a call is refused without the key the sign-in made");
        provider.Descriptor.AddressRule.Should().Be(ModelAddressRule.Fixed);
        provider.Descriptor.SignInReturn.Should().Be(new Uri("http://localhost:53694/auth/callback"));
        provider.FixedAddress.Should().Be(new Uri("https://api.poe.com/v1/"));

        await provider.CreateChatClient(connection, key, PoeRig.ModelId, new ModelSettings()).Ask("Hi");
        settings.CurrentValue = new PoeSignInOptions
        {
            ApiAddress = new Uri("https://api.example.test/v1/"),
            RedirectUri = new Uri("http://localhost:9/auth/callback"),
        };
        await provider.CreateChatClient(connection, key, PoeRig.ModelId, new ModelSettings()).Ask("Hi");

        provider.FixedAddress.Should().Be(new Uri("https://api.example.test/v1/"));
        provider.Descriptor.SignInReturn.Should().Be(new Uri("http://localhost:9/auth/callback"));
        handler.Requests[0].Uri.Host.Should().Be("api.poe.com");
        handler.Requests[1].Uri.Host.Should().Be("api.example.test");
    }

    #endregion
}
