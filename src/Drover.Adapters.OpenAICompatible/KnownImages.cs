namespace Drover.Adapters.OpenAICompatible;

/// <summary>Provider image metadata takes precedence over the fallback rules for published image model ids.</summary>
internal static class KnownImages
{
    #region Public Methods

    public static ModelCapabilities Mark(ModelCapabilities capabilities, string id, JsonElement metadata = default)
    {
        var image = IsImageId(id);
        if (metadata.ValueKind == JsonValueKind.Object)
        {
            if (metadata.TryGetProperty("type", out var type) && type.ValueKind == JsonValueKind.String)
            {
                image = type.GetString() is "image" or "image-generation";
            }
            else if (metadata.TryGetProperty("architecture", out var architecture)
                && architecture.TryGetProperty("output_modalities", out var modalities)
                && modalities.ValueKind == JsonValueKind.Array)
            {
                image = modalities.EnumerateArray().Any(value => value.ValueKind == JsonValueKind.String
                    && value.GetString() == "image");
            }
        }

        return capabilities with { ImageGeneration = image };
    }

    public static bool IsImageId(string id) =>
        id.StartsWith("gpt-image-", StringComparison.OrdinalIgnoreCase)
        || id.StartsWith("dall-e-", StringComparison.OrdinalIgnoreCase)
        || (id.StartsWith("grok-", StringComparison.OrdinalIgnoreCase)
            && id.Contains("image", StringComparison.OrdinalIgnoreCase));

    #endregion
}
