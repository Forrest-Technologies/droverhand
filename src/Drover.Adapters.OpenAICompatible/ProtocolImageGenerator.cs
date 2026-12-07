namespace Drover.Adapters.OpenAICompatible;

/// <summary>Generates one image through the compatible images protocol.</summary>
internal sealed class ProtocolImageGenerator(HttpClient client, bool officialEndpoint = false)
{
    #region Private Fields

    public const string HighFidelityModel = "gpt-image-1";

    private const decimal MaxReportedCost = 1_000m;

    private static readonly byte[] pngSignature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];

    #endregion

    #region Public Methods

    /// <summary>The published image models that draw the character of a picture sent to the editing route.</summary>
    public static bool EditsFromReference(string model) =>
        model.StartsWith("gpt-image-", StringComparison.OrdinalIgnoreCase);

    public async Task<ModelImageResult> Generate(
        ModelEndpoint connection,
        string? apiKey,
        ModelImageRequest generation,
        CancellationToken cancellationToken)
    {
        var edit = officialEndpoint && generation.Reference is not null && EditsFromReference(generation.Model);
        using var request = new HttpRequestMessage(
            HttpMethod.Post,
            new Uri(WithTrailingSlash(connection.BaseAddress), edit ? "images/edits" : "images/generations"));
        request.Content = edit ? EditBody(generation) : GenerationBody(generation, officialEndpoint);

        ProtocolKey.Apply(request, connection.BaseAddress, apiKey);

        try
        {
            using var response = await client.SendAsync(
                request,
                HttpCompletionOption.ResponseHeadersRead,
                cancellationToken);

            if (!response.IsSuccessStatusCode)
            {
                var retryAfter = ProtocolFailureMapping.ParseRetryAfter(
                    response.Headers.TryGetValues("Retry-After", out var values) ? values.FirstOrDefault() : null,
                    DateTimeOffset.UtcNow);
                throw ModelProviderException.FromStatus((int)response.StatusCode, retryAfter);
            }

            var maxResponseBytes = checked((generation.MaxBytes * 2) + 4096);
            using var document = await BoundedResponse.ReadJson(
                response.Content,
                maxResponseBytes,
                "image answer",
                cancellationToken);
            return Read(document.RootElement, generation);
        }
        catch (Exception exception) when (exception is JsonException or FormatException or InvalidOperationException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (ProtocolFailureMapping.TryMap(exception, out var mapped))
        {
            throw mapped;
        }
    }

    #endregion

    #region Request Bodies

    private static JsonContent GenerationBody(ModelImageRequest generation, bool providerEndpoint)
    {
        var body = new JsonObject
        {
            ["prompt"] = generation.Prompt,
            ["model"] = generation.Model,
            ["n"] = 1,
        };
        if (generation.Model.StartsWith("grok-", StringComparison.OrdinalIgnoreCase))
        {
            body["response_format"] = "b64_json";
            body["aspect_ratio"] = generation.Size switch
            {
                "1536x1024" => "3:2",
                "1024x1536" => "2:3",
                _ => "1:1",
            };
        }
        else
        {
            body["size"] = generation.Size;
            if (generation.Model.StartsWith("dall-e-", StringComparison.OrdinalIgnoreCase))
            {
                body["response_format"] = "b64_json";
            }
            else
            {
                body["output_format"] = "png";
            }
        }

        if (providerEndpoint && generation.TransparentBackground)
        {
            body["background"] = "transparent";
        }

        return JsonContent.Create(body);
    }

    // The editing route takes a form, with the picture as a file. The exact model that offers it is asked to hold
    // closely to the picture, which is what keeps a face the same face.
    private static MultipartFormDataContent EditBody(ModelImageRequest generation)
    {
        var reference = generation.Reference!;
        var picture = new ByteArrayContent(reference.Data.ToArray());
        picture.Headers.ContentType = new MediaTypeHeaderValue(reference.MediaType);
        var form = new MultipartFormDataContent
        {
            { new StringContent(generation.Model), "model" },
            { new StringContent(generation.Prompt), "prompt" },
            { new StringContent(generation.Size), "size" },
            { new StringContent("1"), "n" },
            { new StringContent("png"), "output_format" },
            { picture, "image", "reference.png" },
        };
        if (string.Equals(generation.Model, HighFidelityModel, StringComparison.OrdinalIgnoreCase))
        {
            form.Add(new StringContent("high"), "input_fidelity");
        }

        return form;
    }

    #endregion

    #region Response Reading

    private static ModelImageResult Read(JsonElement root, ModelImageRequest request)
    {
        if (!root.TryGetProperty("data", out var data)
            || data.ValueKind != JsonValueKind.Array
            || data.GetArrayLength() != 1
            || !data[0].TryGetProperty("b64_json", out var encoded)
            || encoded.ValueKind != JsonValueKind.String)
        {
            throw new FormatException("The image answer has no image.");
        }

        var bytes = Convert.FromBase64String(encoded.GetString()!);

        if (bytes.Length == 0 || bytes.Length > request.MaxBytes)
        {
            throw ModelProviderException.FromLimit("image answer");
        }

        var jpeg = request.Model.StartsWith("grok-", StringComparison.OrdinalIgnoreCase)
            && bytes.Length >= 3 && bytes[0] == 0xFF && bytes[1] == 0xD8 && bytes[2] == 0xFF;
        if (!jpeg && !bytes.AsSpan().StartsWith(pngSignature))
        {
            throw new FormatException("The image answer is not a PNG.");
        }

        return new ModelImageResult(bytes, jpeg ? "image/jpeg" : "image/png", request.Model)
        {
            Usage = ReadUsage(root),
        };
    }

    private static ModelImageUsage ReadUsage(JsonElement root)
    {
        if (!root.TryGetProperty("usage", out var usage) || usage.ValueKind != JsonValueKind.Object)
        {
            return new ModelImageUsage();
        }

        var currency = ReadString(usage, "currency")?.Trim().ToUpperInvariant() ?? "USD";
        var validCurrency = currency.Length is >= 3 and <= 8 && currency.All(char.IsAsciiLetterUpper);
        return new ModelImageUsage
        {
            InputTokens = ReadCount(usage, "input_tokens"),
            OutputTokens = ReadCount(usage, "output_tokens"),
            Cost = validCurrency ? ReadCost(usage) : null,
            Currency = validCurrency ? currency : "USD",
        };
    }

    private static int ReadCount(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.Number
        && value.TryGetInt32(out var count) && count >= 0 ? count : 0;

    private static decimal? ReadCost(JsonElement element) =>
        element.TryGetProperty("cost", out var value) && value.ValueKind is JsonValueKind.Number
        && value.TryGetDecimal(out var cost) && cost is >= 0 and <= MaxReportedCost ? cost : null;

    private static string? ReadString(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    #endregion

    #region Private Methods

    private static Uri WithTrailingSlash(Uri address) =>
        address.AbsoluteUri.EndsWith('/') ? address : new Uri($"{address.AbsoluteUri}/");

    #endregion
}
