namespace Drover.Adapters.Gemini;

/// <summary>One bounded image through generateContent, without keeping provider state.</summary>
internal sealed class GeminiImageGenerator(HttpClient client)
{
    #region Public Methods

    public async Task<ModelImageResult> Generate(
        string? apiKey,
        ModelImageRequest generation,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrEmpty(apiKey))
        {
            throw ModelProviderException.FromStatus((int)HttpStatusCode.Unauthorized);
        }

        using var request = new HttpRequestMessage(HttpMethod.Post,
            new Uri(GeminiProvider.BaseAddress, $"v1beta/models/{Uri.EscapeDataString(generation.Model)}:generateContent"));
        request.Headers.TryAddWithoutValidation(GeminiChatClient.KeyHeader, apiKey);
        var parts = new JsonArray();
        if (generation.Reference is { } reference)
        {
            parts.Add(new JsonObject
            {
                ["inlineData"] = new JsonObject
                {
                    ["mimeType"] = reference.MediaType,
                    ["data"] = Convert.ToBase64String(reference.Data.Span),
                },
            });
        }

        parts.Add(new JsonObject { ["text"] = generation.Prompt });
        request.Content = JsonContent.Create(new JsonObject
        {
            ["contents"] = new JsonArray(new JsonObject
            {
                ["parts"] = parts,
            }),
            ["generationConfig"] = new JsonObject
            {
                ["responseModalities"] = new JsonArray("TEXT", "IMAGE"),
                ["imageConfig"] = new JsonObject { ["aspectRatio"] = AspectRatio(generation.Size) },
            },
        });

        try
        {
            using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
            if (!response.IsSuccessStatusCode)
            {
                throw (await GeminiFailures.Read(response, cancellationToken)).Exception;
            }

            using var document = await BoundedResponse.ReadJson(response.Content,
                checked((generation.MaxBytes * 2) + 4096), "image answer", cancellationToken);
            return Read(document.RootElement, generation);
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or FormatException
            or KeyNotFoundException)
        {
            throw ModelProviderException.FromMalformedResponse();
        }
        catch (Exception exception) when (GeminiFailures.TryMap(exception, out var mapped))
        {
            throw mapped;
        }
    }

    #endregion

    #region Private Methods

    private static ModelImageResult Read(JsonElement root, ModelImageRequest request)
    {
        var candidates = root.GetProperty("candidates");
        if (candidates.GetArrayLength() != 1)
        {
            throw ModelProviderException.FromRefusal("The provider did not return one picture. Try another description.");
        }

        var images = candidates[0].GetProperty("content").GetProperty("parts").EnumerateArray()
            .Where(part => part.TryGetProperty("inlineData", out _) &&
                (!part.TryGetProperty("thought", out var thought) || thought.ValueKind != JsonValueKind.True))
            .Select(part => part.GetProperty("inlineData"))
            .ToArray();
        if (images.Length != 1)
        {
            throw ModelProviderException.FromRefusal("The provider did not return one picture. Try another description.");
        }

        var mediaType = images[0].GetProperty("mimeType").GetString();
        if (mediaType is not ("image/png" or "image/jpeg" or "image/webp"))
        {
            throw ModelProviderException.FromMalformedResponse();
        }

        var bytes = Convert.FromBase64String(images[0].GetProperty("data").GetString()!);
        if (bytes.Length == 0 || bytes.Length > request.MaxBytes)
        {
            throw ModelProviderException.FromLimit("image answer");
        }

        var usage = root.TryGetProperty("usageMetadata", out var found) ? found : default;
        return new ModelImageResult(bytes, mediaType, request.Model)
        {
            Usage = new ModelImageUsage
            {
                InputTokens = Count(usage, "promptTokenCount"),
                OutputTokens = Count(usage, "candidatesTokenCount") + Count(usage, "thoughtsTokenCount"),
            },
        };
    }

    private static long Count(JsonElement usage, string name) =>
        usage.ValueKind == JsonValueKind.Object && usage.TryGetProperty(name, out var value)
        && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var count) && count >= 0 ? count : 0;

    private static string AspectRatio(string size) => size switch
    {
        "1536x1024" => "3:2",
        "1024x1536" => "2:3",
        _ => "1:1",
    };

    #endregion
}
