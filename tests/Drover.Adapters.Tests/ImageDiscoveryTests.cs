namespace Drover.Adapters.Tests;

/// <summary>Image discovery and generation on recorded provider responses, with no live credentials.</summary>
public sealed class ImageDiscoveryTests
{
    #region Properties

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Public Methods

    [Fact]
    public async Task Venice_catalog_lists_its_image_models()
    {
        var handler = ReadFixture("""
            {"exchanges":[
              {"path":"/models","body":{"data":[{"id":"sample-text","type":"text","model_spec":{}}]}},
              {"path":"/models","body":{"data":[{"id":"sample-picture","type":"image","model_spec":{}}]}},
              {"path":"/models/traits","body":{"data":{}}}
            ]}
            """);
        var provider = ProviderBuilders.Venice(new FixtureHttpClientFactory(handler));
        var models = await provider.ListModels(new("venice", VeniceProvider.BaseAddress), null, Token);

        models.Should().HaveCount(2);
        models.Single(model => model.Id == "sample-picture").Capabilities.ImageGeneration.Should().BeTrue();
        handler.Requests.Select(request => request.Uri.Query).Should()
            .Contain("?type=text").And.Contain("?type=image");
    }

    [Theory]
    [InlineData("gpt-image-1", true)]
    [InlineData("gpt-image-1-mini", true)]
    [InlineData("dall-e-3", true)]
    [InlineData("grok-2-image-1212", true)]
    [InlineData("grok-imagine-image", true)]
    [InlineData("sample-chat", false)]
    [InlineData("sample-image-reader", false)]
    public async Task OpenAI_compatible_image_model_ids_are_marked_able_to_make_images(string id, bool expected)
    {
        var handler = BuildModels($$$$"""{"data":[{"id":"{{{{id}}}}"}]}""");
        var provider = new OpenAICompatibleProvider(new FixtureHttpClientFactory(handler));
        var models = await provider.ListModels(new(provider.Kind, CompatibleRig.Address), null, Token);

        models.Should().ContainSingle().Which.Capabilities.ImageGeneration.Should().Be(expected);
    }

    [Theory]
    [InlineData("sample-picture", "image", true)]
    [InlineData("gpt-image-1", "text", false)]
    public async Task Provider_type_overrides_the_image_name_rule(string id, string type, bool expected)
    {
        var provider = new OpenAICompatibleProvider(new FixtureHttpClientFactory(
            BuildModels($$$$"""{"data":[{"id":"{{{{id}}}}","type":"{{{{type}}}}"}]}""")));
        var models = await provider.ListModels(new(provider.Kind, CompatibleRig.Address), null, Token);

        models.Should().ContainSingle().Which.Capabilities.ImageGeneration.Should().Be(expected);
    }

    [Fact]
    public async Task Gemini_connection_can_generate_a_look_picture()
    {
        var png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII=";
        var handler = ReadFixture($$$$"""
            {"exchanges":[
              {"path":"/v1beta/models","body":{"models":[
                {"name":"models/gemini-2.5-flash-image","supportedGenerationMethods":["generateContent"]}]}},
              {"method":"POST","path":":generateContent","body":{
                "candidates":[{"content":{"parts":[{"inlineData":{"mimeType":"image/png","data":"{{{{png}}}}"}}]}}],
                "usageMetadata":{"promptTokenCount":3,"candidatesTokenCount":5}}}
            ]}
            """);
        var provider = new GeminiProvider(new FixtureHttpClientFactory(handler));
        var endpoint = new ModelEndpoint(provider.Kind, GeminiProvider.BaseAddress);
        var key = TestKeys.Generate();
        var models = await provider.ListModels(endpoint, key, Token);
        models.Should().ContainSingle().Which.Capabilities.ImageGeneration.Should().BeTrue();

        var result = await provider.Generate(endpoint, key,
            new ModelImageRequest("A made-up robot", models[0].Id, "1024x1024", 4096), Token);

        result.Data.ToArray().Should().Equal(Convert.FromBase64String(png));
        result.Usage.InputTokens.Should().Be(3);
        result.Usage.OutputTokens.Should().Be(5);
        var sent = handler.Requests.Last();
        sent.Headers["x-goog-api-key"].Should().Be(key);
        sent.Json.GetProperty("generationConfig").GetProperty("imageConfig").GetProperty("aspectRatio")
            .GetString().Should().Be("1:1");
    }

    [Fact]
    public async Task Compatible_image_requests_use_inline_legacy_output_and_accept_xai_jpeg()
    {
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xE0];
        var handler = ReadFixture($$$$"""
            {"exchanges":[{"method":"POST","path":"/images/generations",
              "body":{"data":[{"b64_json":"{{{{Convert.ToBase64String(jpeg)}}}}"}]}}]}
            """);
        var provider = new OpenAICompatibleProvider(new FixtureHttpClientFactory(handler));
        var result = await provider.Generate(new(provider.Kind, CompatibleRig.Address), TestKeys.Generate(),
            new ModelImageRequest("A made-up robot", "grok-imagine-image", "1024x1024", 1024), Token);

        result.MediaType.Should().Be("image/jpeg");
        result.Data.ToArray().Should().Equal(jpeg);
        var sent = handler.Requests.Should().ContainSingle().Which.Json;
        sent.GetProperty("response_format").GetString().Should().Be("b64_json");
        sent.GetProperty("aspect_ratio").GetString().Should().Be("1:1");
        sent.TryGetProperty("size", out _).Should().BeFalse();
        sent.TryGetProperty("output_format", out _).Should().BeFalse();
    }

    [Fact]
    public async Task First_party_key_connection_discovers_image_models()
    {
        var provider = new OpenAIProvider(new FixtureHttpClientFactory(BuildModels(
            """{"data":[{"id":"gpt-image-1"},{"id":"sample-chat"}]}""")));
        var models = await provider.ListModels(new(provider.Kind, OpenAIProvider.BaseAddress), TestKeys.Generate(), Token);

        models.Single(model => model.Id == "gpt-image-1").Capabilities.ImageGeneration.Should().BeTrue();
        models.Single(model => model.Id == "sample-chat").Capabilities.ImageGeneration.Should().BeFalse();
        provider.Should().BeAssignableTo<IModelImageGenerator>();
    }

    [Theory]
    [InlineData(4, "AQIDBAU=")]
    [InlineData(1024, "not-base64")]
    public async Task Gemini_refuses_oversized_or_malformed_image_responses(int maximum, string data)
    {
        var handler = ReadFixture($$$$"""
            {"exchanges":[{"method":"POST","path":":generateContent","body":{
              "candidates":[{"content":{"parts":[{"inlineData":{"mimeType":"image/png","data":"{{{{data}}}}"}}]}}]}
            }]}
            """);
        var provider = new GeminiProvider(new FixtureHttpClientFactory(handler));
        var generate = async () => await provider.Generate(new(provider.Kind, GeminiProvider.BaseAddress),
            TestKeys.Generate(), new ModelImageRequest("A made-up robot", "gemini-2.5-flash-image", "1024x1024", maximum), Token);

        await generate.Should().ThrowAsync<ModelProviderException>();
    }

    #endregion

    #region Private Methods

    private static RecordedHandler BuildModels(string body) => ReadFixture($$$$"""
        {"exchanges":[{"path":"/models","body":{{{{body}}}}}]}
        """);

    private static RecordedHandler ReadFixture(string body)
    {
        var fixture = JsonNode.Parse(body)!.AsObject();
        fixture["provenance"] = "hand-written";
        fixture["note"] = "Image catalog and generation protocol regression from provider documentation.";
        return new RecordedHandler(RecordedFixture.Parse(fixture.ToJsonString()));
    }

    #endregion
}
