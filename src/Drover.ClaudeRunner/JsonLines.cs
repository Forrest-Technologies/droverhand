namespace Drover.ClaudeRunner;

/// <summary>Reads JSON the runner did not write: the tool's output and callers' bodies.</summary>
public static class JsonLines
{
    #region Public Methods

    /// <summary>The JSON in <paramref name="text"/>, or null when it is not JSON.</summary>
    public static JsonNode? Read(string text)
    {
        try
        {
            return JsonNode.Parse(text);
        }
        // Text that is not JSON is not one of the lines the runner reads; there is nothing to report about it.
#pragma warning disable DRV0005
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    /// <summary>The JSON body of a request, or null when it is not JSON.</summary>
    public static async Task<JsonNode?> Read(Stream body, CancellationToken cancellation)
    {
        try
        {
            return await JsonNode.ParseAsync(body, cancellationToken: cancellation);
        }
        // A body that is not JSON is refused by the caller with a plain answer.
#pragma warning disable DRV0005
        catch (JsonException)
        {
            return null;
        }
#pragma warning restore DRV0005
    }

    #endregion
}
