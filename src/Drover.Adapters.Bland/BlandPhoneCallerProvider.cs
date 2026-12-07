namespace Drover.Adapters.Bland;

/// <summary>
/// The Bland phone provider, at <c>https://api.bland.ai/v1/</c>. Bland is not another host, so a connection never
/// carries an address: the one fixed address is here, and the key is the only thing a space supplies.
/// </summary>
public sealed class BlandPhoneCallerProvider(IHttpClientFactory clients) : IPhoneCallerProvider
{
    #region Private Fields

    /// <summary>The one client every call to Bland goes through. The server puts the checked outbound handler on it.</summary>
    public const string HttpClientName = "Drover.Phone.Bland";

    /// <summary>The most bytes one answer may hold. A call record with a long transcript fits well inside it.</summary>
    public const int MaxAnswerBytes = 4 * 1024 * 1024;

    #endregion

    #region Properties

    public string Kind => "bland";

    public string DisplayName => "Bland";

    public PhoneCapabilities Capabilities => PhoneCapabilities.Calls;

    public Uri? FixedAddress => new("https://api.bland.ai/v1/");

    public string? KeyHint => "Made in your Bland account, under API keys.";

    #endregion

    #region Interface Implementations

    public IPhoneCaller CreateClient(string apiKey) => new BlandPhoneCaller(clients.CreateClient(HttpClientName), apiKey);

    /// <summary>
    /// Asks Bland for the list of voices, which places no call and costs nothing. A key Bland refuses is reported as
    /// one it refused, never echoed; anything else Bland or the network answers is reported without its text.
    /// </summary>
    public async Task<ConnectionTestResult> TestConnection(string apiKey, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(apiKey))
        {
            return ConnectionTestResult.Failed(ModelFailure.InvalidKey, "Bland needs a key. Paste it to connect.");
        }

        using var request = new HttpRequestMessage(HttpMethod.Get, new Uri(FixedAddress!, "voices"));
        BlandWire.Authorize(request, apiKey);

        try
        {
            using var response = await clients.CreateClient(HttpClientName).SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
            return response.StatusCode switch
            {
                HttpStatusCode.OK => ConnectionTestResult.Ok("Connected to Bland."),
                HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden =>
                    ConnectionTestResult.Failed(ModelFailure.InvalidKey, "Bland refused that key. Check it in your Bland account, then paste it again."),
                HttpStatusCode.TooManyRequests =>
                    ConnectionTestResult.Failed(ModelFailure.RetryLater, "Bland is limiting requests. Try again in a minute."),
                _ => ConnectionTestResult.Failed(ModelFailure.Unreachable, $"Bland answered with status {(int)response.StatusCode}."),
            };
        }
        catch (HttpRequestException failure)
        {
            return FailedToReach(failure);
        }
    }

    #endregion

    #region Private Methods

    private static ConnectionTestResult FailedToReach(HttpRequestException failure)
    {
        var blocked = failure as OutboundBlockedException ?? failure.InnerException as OutboundBlockedException;
        return ConnectionTestResult.Failed(
            ModelFailure.Unreachable,
            blocked?.Message ?? "Bland could not be reached. Check the server's network, then try again.");
    }

    #endregion
}
