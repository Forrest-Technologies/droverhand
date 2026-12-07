namespace Drover.Adapters.Bland;

/// <summary>The two requests share one rule: the key goes in the authorization header and nowhere else.</summary>
internal static class BlandWire
{
    #region Public Methods

    /// <summary>Adds the key as Bland expects it: the bare key in the authorization header, never in the address or a body.</summary>
    public static void Authorize(HttpRequestMessage request, string apiKey) =>
        request.Headers.TryAddWithoutValidation("authorization", apiKey);

    #endregion
}
