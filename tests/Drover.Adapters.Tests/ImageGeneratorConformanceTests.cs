namespace Drover.Adapters.Tests;

public sealed class CompatibleImageGeneratorConformanceTests : ImageGeneratorConformance
{
    #region Generation

    [Fact]
    public async Task A_compatible_endpoint_never_receives_the_native_background_field()
    {
        var subject = Start();
        const string Model = "gpt-image-1.5";
        subject.Generator.SupportsTransparentBackground(Model).Should().BeFalse();

        await subject.Generator.Generate(
            subject.Connection,
            subject.ApiKey,
            new ModelImageRequest("A red square.", Model, "1024x1024", 1024 * 1024)
            {
                TransparentBackground = true,
            },
            TestContext.Current.CancellationToken);

        subject.SentRequests().Should().ContainSingle().Which.Json.TryGetProperty("background", out _)
            .Should().BeFalse();
    }

    #endregion

    #region Usage Validation

    [Theory]
    [InlineData(-1, 3000000000L, "-1", "USD")]
    [InlineData(3000000000L, -1, "1", "invalid currency")]
    [InlineData(0, 0, "1000.01", "USD")]
    public async Task Discards_invalid_costs_and_token_counts(long input, long output, string cost, string currency)
    {
        var handler = new RecordedHandler(RecordedFixture.Parse(
            $$"""
            {
              "provenance": "hand-written",
              "note": "Malformed accounting fields on a successful image response",
              "exchanges": [{
                "method": "POST",
                "path": "/images/generations",
                "body": {
                  "data": [{
                    "b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII="
                  }],
                  "usage": {
                    "input_tokens": {{input}}, "output_tokens": {{output}},
                    "cost": {{cost}}, "currency": "{{currency}}"
                  }
                }
              }]
            }
            """));
        var generator = new OpenAICompatibleProvider(new FixtureHttpClientFactory(handler));
        var result = await generator.Generate(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 1024 * 1024),
            TestContext.Current.CancellationToken);

        result.Usage.Should().Be(new ModelImageUsage());
    }

    #endregion

    #region Response Bounds

    [Fact]
    public async Task Refuses_non_png_image_bytes()
    {
        var nonPng = Convert.ToBase64String([0x47, 0x49, 0x46, 0x38, 0x39, 0x61]);
        var generator = GeneratorForBody($$"""{"data":[{"b64_json":"{{nonPng}}"}]}""");

        var call = async () => await generator.Generate(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 1024),
            TestContext.Current.CancellationToken);

        (await call.Should().ThrowAsync<ModelProviderException>())
            .Which.Failure.Should().Be(ModelFailure.Rejected);
    }

    [Fact]
    public async Task Refuses_an_image_larger_than_requested_max_bytes()
    {
        var oversized = new byte[129];
        byte[] pngHeader = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
        pngHeader.CopyTo(oversized, 0);
        var generator = GeneratorForBody($$"""{"data":[{"b64_json":"{{Convert.ToBase64String(oversized)}}"}]}""");

        var call = async () => await generator.Generate(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 128),
            TestContext.Current.CancellationToken);

        var failure = (await call.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.Rejected);
        failure.Message.Should().Contain("larger than this server accepts");
    }

    [Theory]
    [InlineData("[]")]
    [InlineData("""[{"b64_json":"AAAA"},{"b64_json":"BBBB"}]""")]
    public async Task Refuses_a_response_that_does_not_hold_exactly_one_image(string dataJson)
    {
        var generator = GeneratorForBody($$"""{"data":{{dataJson}}}""");

        var call = async () => await generator.Generate(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 1024),
            TestContext.Current.CancellationToken);

        (await call.Should().ThrowAsync<ModelProviderException>())
            .Which.Failure.Should().Be(ModelFailure.Rejected);
    }

    [Fact]
    public async Task Refuses_an_http_response_exceeding_the_wire_cap()
    {
        const int MaxBytes = 64;
        var tooLong = new string('A', (MaxBytes * 2) + 4096 + 100);
        var generator = GeneratorForBody($$"""{"data":[{"b64_json":"{{tooLong}}"}]}""");

        var call = async () => await generator.Generate(
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", MaxBytes),
            TestContext.Current.CancellationToken);

        var failure = (await call.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.Rejected);
        failure.Message.Should().Contain("larger than this server accepts");
    }

    #endregion

    #region Private Methods

    private static OpenAICompatibleProvider GeneratorForBody(string bodyJson) =>
        new(new FixtureHttpClientFactory(new RecordedHandler(RecordedFixture.Parse(
            $$"""
            {
              "provenance": "hand-written",
              "note": "Boundary validation case",
              "exchanges": [{
                "method": "POST",
                "path": "/images/generations",
                "body": {{bodyJson}}
              }]
            }
            """))));

    #endregion

    #region Adapter Hooks

    protected override ImageGeneratorUnderTest Start()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("openai-compatible", "image_generation"));
        var generator = new OpenAICompatibleProvider(new FixtureHttpClientFactory(handler));
        return new ImageGeneratorUnderTest(
            generator,
            new ModelEndpoint(OpenAICompatibleProvider.ConnectionKind, CompatibleRig.Address),
            TestKeys.Generate(),
            "picture-model",
            new ModelImageUsage { InputTokens = 12, OutputTokens = 34 },
            handler.Wire);
    }

    #endregion
}


/// <summary>The provider's own image model, which draws the character of a picture sent to the editing route.</summary>
public sealed class OpenAIImageGeneratorConformanceTests : ImageGeneratorConformance
{
    #region Generation

    [Theory]
    [InlineData("gpt-image-1")]
    [InlineData("GpT-ImAgE-1")]
    [InlineData("GPT-IMAGE-1.5")]
    public Task Native_transparency_support_is_case_insensitive_and_includes_the_reference_model(string model) =>
        AssertTransparencyRequest(model, requested: true, supported: true);

    [Theory]
    [InlineData("gpt-image-1-mini", true, true)]
    [InlineData("gpt-image-1.5", true, true)]
    [InlineData("gpt-image-1.5", false, true)]
    [InlineData("gpt-image-2.5-sunburst", true, true)]
    [InlineData("gpt-image-2.5-flare-2026-09-08", true, true)]
    [InlineData("gpt-image-2", true, false)]
    [InlineData("gpt-image-unknown", true, false)]
    [InlineData("dall-e-3", true, false)]
    public Task Native_transparency_is_sent_only_when_requested_and_supported(
        string model, bool requested, bool supported) =>
        AssertTransparencyRequest(model, requested, supported);

    #endregion

    #region Private Methods

    private async Task AssertTransparencyRequest(string model, bool requested, bool supported)
    {
        var subject = Start();
        subject.Generator.SupportsTransparentBackground(model).Should().Be(supported);

        await subject.Generator.Generate(
            subject.Connection,
            subject.ApiKey,
            new ModelImageRequest("A red square.", model, "1024x1024", 1024 * 1024)
            {
                TransparentBackground = requested,
            },
            TestContext.Current.CancellationToken);

        var sent = subject.SentRequests().Should().ContainSingle().Which.Json;
        sent.TryGetProperty("background", out var background).Should().Be(requested && supported);
        if (requested && supported)
        {
            background.GetString().Should().Be("transparent");
            sent.GetProperty("output_format").GetString().Should().Be("png");
        }
    }

    #endregion

    #region Adapter Hooks

    protected override ImageGeneratorUnderTest Start()
    {
        const string Answer = """
            {
              "data": [{
                "b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII="
              }],
              "usage": { "input_tokens": 12, "output_tokens": 34 }
            }
            """;
        var handler = new RecordedHandler(RecordedFixture.Parse(
            $$"""
            {
              "provenance": "hand-written",
              "note": "Shaped from the public images format: one answer for generating and one for editing from a picture.",
              "exchanges": [
                { "method": "POST", "path": "/images/generations", "body": {{Answer}} },
                { "method": "POST", "path": "/images/edits", "body": {{Answer}} }
              ]
            }
            """));
        var generator = new OpenAIProvider(new FixtureHttpClientFactory(handler));
        return new ImageGeneratorUnderTest(
            generator,
            new ModelEndpoint(OpenAIProvider.ConnectionKind, OpenAIProvider.BaseAddress),
            TestKeys.Generate(),
            "gpt-image-1",
            new ModelImageUsage { InputTokens = 12, OutputTokens = 34 },
            handler.Wire);
    }

    protected override void AssertReferenceRequest(WireRequest sent, ModelImageRequest request)
    {
        sent.Uri.AbsolutePath.Should().EndWith("/images/edits");
        sent.Body.Should().Contain("name=model").And.Contain(request.Model);
        sent.Body.Should().Contain("name=prompt").And.Contain(request.Prompt);
        sent.Body.Should().Contain("name=image; filename=reference.png");
        sent.Body.Should().Contain("Content-Type: image/png");
        sent.Body.Should().Contain("name=input_fidelity", "this model is asked to hold closely to the picture");
    }

    #endregion
}


public sealed class VeniceImageGeneratorConformanceTests : ImageGeneratorConformance
{
    #region Adapter Hooks

    protected override ImageGeneratorUnderTest Start()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("venice", "image_generation"));
        var generator = ProviderBuilders.Venice(new FixtureHttpClientFactory(handler));
        return new ImageGeneratorUnderTest(
            generator,
            new ModelEndpoint(VeniceProvider.ConnectionKind, VeniceProvider.BaseAddress),
            TestKeys.Generate(),
            "picture-model",
            new ModelImageUsage { Cost = 0.04m },
            handler.Wire);
    }

    #endregion
}


public sealed class VeniceImageGeneratorPricingTests
{
    #region Pricing

    [Fact]
    public async Task Leaves_tiered_image_catalog_pricing_unknown_instead_of_guessing()
    {
        var handler = new RecordedHandler(Fixture(
            """
            {
              "id": "picture-model",
              "model_spec": {
                "pricing": {
                  "generation": { "usd": 0.04 },
                  "resolutions": { "1K": { "usd": 0.04 } }
                }
              }
            }
            """));
        var provider = ProviderBuilders.Venice(new FixtureHttpClientFactory(handler));

        var result = await provider.Generate(
            new ModelEndpoint(VeniceProvider.ConnectionKind, VeniceProvider.BaseAddress),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 1024 * 1024),
            TestContext.Current.CancellationToken);

        result.Usage.Cost.Should().BeNull();
    }

    [Fact]
    public async Task Refuses_a_model_missing_from_the_current_image_catalog_without_generating()
    {
        var handler = new RecordedHandler(Fixture(
            """
            {
              "id": "another-model",
              "model_spec": { "pricing": { "generation": { "usd": 0.04 } } }
            }
            """));
        var provider = ProviderBuilders.Venice(new FixtureHttpClientFactory(handler));
        var generate = async () => await provider.Generate(
            new ModelEndpoint(VeniceProvider.ConnectionKind, VeniceProvider.BaseAddress),
            TestKeys.Generate(),
            new ModelImageRequest("A red square.", "picture-model", "1024x1024", 1024 * 1024),
            TestContext.Current.CancellationToken);

        (await generate.Should().ThrowAsync<ModelProviderException>()).Which.Failure.Should().Be(ModelFailure.Rejected);
        handler.Requests.Should().ContainSingle().Which.Method.Should().Be(HttpMethod.Get);
    }

    #endregion

    #region Private Methods

    private static RecordedFixture Fixture(string model) => RecordedFixture.Parse(
        $$$"""
        {
          "provenance": "hand-written",
          "note": "hand-written from the documented image catalog pricing shapes",
          "exchanges": [
            { "method": "GET", "path": "/models", "body": { "data": [{{{model}}}] } },
            {
              "method": "POST",
              "path": "/images/generations",
              "body": {
                "data": [
                  {
                    "b64_json":
                      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII="
                  }
                ]
              }
            }
          ]
        }
        """);

    #endregion
}
