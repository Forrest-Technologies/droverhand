namespace Drover.Adapters.Conformance.Images;

/// <summary>The shared wire and result contract for every image adapter.</summary>
public abstract class ImageGeneratorConformance
{
    #region Adapter Hooks

    protected abstract ImageGeneratorUnderTest Start();

    protected virtual void AssertGenerationRequest(WireRequest sent, ModelImageRequest request)
    {
        sent.Method.Should().Be("POST");
        sent.Uri.AbsolutePath.Should().EndWith("/images/generations");
        sent.Json.GetProperty("prompt").GetString().Should().Be(request.Prompt);
        sent.Json.GetProperty("model").GetString().Should().Be(request.Model);
        sent.Json.GetProperty("size").GetString().Should().Be(request.Size);
        sent.Json.GetProperty("n").GetInt32().Should().Be(1);
        sent.Json.GetProperty("output_format").GetString().Should().Be("png");
        sent.Json.TryGetProperty("response_format", out _).Should().BeFalse();
    }

    /// <summary>
    /// How this adapter's wire carries a reference picture. An adapter with a model that keeps one overrides this;
    /// the others are never sent one and are held to the plain generation request.
    /// </summary>
    protected virtual void AssertReferenceRequest(WireRequest sent, ModelImageRequest request) =>
        throw new NotSupportedException(
            "An adapter whose model keeps a reference picture must say how the picture is sent.");

    #endregion

    #region Generation

    [Fact]
    public async Task Generates_one_bounded_png_and_reports_usage()
    {
        var subject = Start();
        var request = new ModelImageRequest(
            "A red square on a plain background.",
            subject.Model,
            "1024x1024",
            1024 * 1024);

        var result = await subject.Generator.Generate(
            subject.Connection,
            subject.ApiKey,
            request,
            CancellationToken.None);

        result.Data.Span[..8].ToArray().Should().Equal([137, 80, 78, 71, 13, 10, 26, 10]);
        result.MediaType.Should().Be("image/png");
        result.Model.Should().Be(subject.Model);
        result.Usage.Should().Be(subject.ExpectedUsage);

        var sent = subject.SentRequests().Where(wire => wire.Method == "POST").Should().ContainSingle().Which;
        AssertGenerationRequest(sent, request);
    }

    [Fact]
    public async Task Sends_the_reference_picture_exactly_when_the_model_keeps_one()
    {
        var subject = Start();
        byte[] picture = [137, 80, 78, 71, 13, 10, 26, 10, 1, 2, 3, 4];
        var request = new ModelImageRequest(
            "The same character, smiling.",
            subject.Model,
            "1024x1024",
            1024 * 1024)
        {
            Reference = new ModelReferenceImage(picture, "image/png"),
        };

        var result = await subject.Generator.Generate(
            subject.Connection,
            subject.ApiKey,
            request,
            CancellationToken.None);

        result.MediaType.Should().Be("image/png");
        var sent = subject.SentRequests().Where(wire => wire.Method == "POST").Should().ContainSingle().Which;
        if (subject.Generator.KeepsReference(subject.Model))
        {
            AssertReferenceRequest(sent, request);
        }
        else
        {
            AssertGenerationRequest(sent, request);
        }
    }

    #endregion
}


/// <summary>An image adapter wired to one recorded response.</summary>
public sealed record ImageGeneratorUnderTest(
    IModelImageGenerator Generator,
    ModelEndpoint Connection,
    string ApiKey,
    string Model,
    ModelImageUsage ExpectedUsage,
    Func<IReadOnlyList<WireRequest>> SentRequests);
