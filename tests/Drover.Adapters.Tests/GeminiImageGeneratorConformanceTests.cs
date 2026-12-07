namespace Drover.Adapters.Tests;

/// <summary>The same bounded image and usage contract on Gemini's own wire.</summary>
public sealed class GeminiImageGeneratorConformanceTests : ImageGeneratorConformance
{
    #region Overrides

    protected override ImageGeneratorUnderTest Start()
    {
        var handler = new RecordedHandler(RecordedFixture.Parse("""
            {
              "provenance":"hand-written",
              "note":"generateContent inline image and usage, from the provider API reference.",
              "exchanges":[{"method":"POST","path":":generateContent","body":{
                "candidates":[{"content":{"parts":[{"inlineData":{
                  "mimeType":"image/png",
                  "data":"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII="
                }}]}}],
                "usageMetadata":{"promptTokenCount":3,"candidatesTokenCount":5}
              }}]
            }
            """));
        var provider = new GeminiProvider(new FixtureHttpClientFactory(handler));
        return new(provider, new(provider.Kind, GeminiProvider.BaseAddress), TestKeys.Generate(),
            "gemini-2.5-flash-image", new ModelImageUsage { InputTokens = 3, OutputTokens = 5 }, handler.Wire);
    }

    protected override void AssertGenerationRequest(WireRequest sent, ModelImageRequest request)
    {
        sent.Method.Should().Be("POST");
        sent.Uri.AbsolutePath.Should().EndWith($"/models/{request.Model}:generateContent");
        sent.Json.GetProperty("contents")[0].GetProperty("parts")[0].GetProperty("text")
            .GetString().Should().Be(request.Prompt);
        var configuration = sent.Json.GetProperty("generationConfig");
        configuration.GetProperty("responseModalities").EnumerateArray().Select(value => value.GetString())
            .Should().Equal("TEXT", "IMAGE");
        configuration.GetProperty("imageConfig").GetProperty("aspectRatio").GetString().Should().Be("1:1");
    }

    protected override void AssertReferenceRequest(WireRequest sent, ModelImageRequest request)
    {
        sent.Uri.AbsolutePath.Should().EndWith($"/models/{request.Model}:generateContent");
        var parts = sent.Json.GetProperty("contents")[0].GetProperty("parts");
        var picture = parts[0].GetProperty("inlineData");
        picture.GetProperty("mimeType").GetString().Should().Be(request.Reference!.MediaType);
        picture.GetProperty("data").GetString().Should().Be(Convert.ToBase64String(request.Reference.Data.Span));
        parts[1].GetProperty("text").GetString().Should().Be(request.Prompt);
    }

    #endregion
}
