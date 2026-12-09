namespace Drover.Client;

/// <summary>
/// The typed client for Drover's API. Every screen goes through it, in the browser and in the app shell alike, so
/// there is one data path. The calls live in partial files by area; this file holds what they share. A host that knows
/// when it leaves the screen hands in a <see cref="StreamPresence"/>, and the live streams close while it is away.
/// </summary>
public sealed partial class DroverApi(
    HttpClient http,
    StreamPresence? presence = null,
    TimeProvider? timeProvider = null,
    Func<Uri?>? signedInOrigin = null)
{
    #region Private Fields

    private const string AntiforgeryHeader = "X-XSRF-TOKEN";

    private static readonly TimeSpan defaultLimit = TimeSpan.FromSeconds(100);

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    #endregion

    #region Properties

    /// <summary>
    /// The antiforgery request token, read by the host from the <c>XSRF-TOKEN</c> cookie. When set, every
    /// state-changing request carries it; the server refuses those without it.
    /// </summary>
    public string? AntiforgeryToken { get; set; }

    /// <summary>
    /// The origin of the server this client is signed in to (scheme, host, and non-default port, with no trailing
    /// slash). In a browser this comes from the client's base address; on a device it comes from the server address
    /// the person chose.
    /// </summary>
    public string Origin => (signedInOrigin?.Invoke() ?? http.BaseAddress)?.GetLeftPart(UriPartial.Authority) ?? string.Empty;

    #endregion

    #region Private Methods

    private static string Space(Guid spaceId) => $"api/spaces/{spaceId}";

    private async Task<T> Get<T>(string path, CancellationToken cancellationToken)
    {
        using var response = await Get(path, cancellationToken);
        return await Read<T>(response, cancellationToken);
    }

    private Task<HttpResponseMessage> Get(
        string path,
        CancellationToken cancellationToken,
        HttpCompletionOption completion = HttpCompletionOption.ResponseContentRead) =>
        Send(HttpMethod.Get, path, null, cancellationToken, completion: completion);

    private Task<T> Post<T>(string path, object? body, CancellationToken cancellationToken, TimeSpan? limit = null) =>
        Send<T>(HttpMethod.Post, path, body, cancellationToken, limit);

    private async Task<T> Send<T>(
        HttpMethod method,
        string path,
        object? body,
        CancellationToken cancellationToken,
        TimeSpan? limit = null)
    {
        using var response = await Send(method, path, body, cancellationToken, limit);
        return await Read<T>(response, cancellationToken);
    }

    /// <summary>A state-changing request whose answer has no body. A refusal throws like any other.</summary>
    private Task SendForNothing(
        HttpMethod method, string path, CancellationToken cancellationToken, TimeSpan? limit = null) =>
        SendForNothing(method, path, null, cancellationToken, limit);

    private async Task SendForNothing(
        HttpMethod method, string path, object? body, CancellationToken cancellationToken, TimeSpan? limit = null)
    {
        using var response = await Send(method, path, body, cancellationToken, limit);

        if (!response.IsSuccessStatusCode)
        {
            throw await DroverApiException.From(response, cancellationToken);
        }
    }

    private async Task<HttpResponseMessage> Send(
        HttpMethod method,
        string path,
        object? body,
        CancellationToken cancellationToken,
        TimeSpan? limit = null,
        HttpCompletionOption completion = HttpCompletionOption.ResponseContentRead)
    {
        using var request = new HttpRequestMessage(method, path);

        if (body is not null)
        {
            request.Content = JsonContent.Create(body, body.GetType(), options: json);
        }

        if (method != HttpMethod.Get && AntiforgeryToken is { Length: > 0 } token)
        {
            request.Headers.Add(AntiforgeryHeader, token);
        }

        return await Send(request, cancellationToken, completion, limit);
    }

    private Task<HttpResponseMessage> Send(
        HttpRequestMessage request,
        CancellationToken cancellationToken,
        HttpCompletionOption completion = HttpCompletionOption.ResponseContentRead,
        TimeSpan? limit = null) =>
        SendWithLimit(http, request, completion, timeProvider, limit, cancellationToken);

    #endregion

    #region Request Transport

    internal static async Task<HttpResponseMessage> SendWithLimit(
        HttpClient http,
        HttpRequestMessage request,
        HttpCompletionOption completion,
        TimeProvider? timeProvider,
        TimeSpan? limit,
        CancellationToken cancellationToken)
    {
        using var deadline = new CancellationTokenSource(limit ?? defaultLimit, timeProvider ?? TimeProvider.System);
        using var sending = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, deadline.Token);

        try
        {
            return await http.SendAsync(request, completion, sending.Token);
        }
        catch (OperationCanceledException) when (deadline.IsCancellationRequested && !cancellationToken.IsCancellationRequested)
        {
            throw new TaskCanceledException("The request ran out of time.", new TimeoutException());
        }
    }

    #endregion

    #region Response Reading

    private static async Task<T> Read<T>(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (!response.IsSuccessStatusCode)
        {
            throw await DroverApiException.From(response, cancellationToken);
        }

        return await response.Content.ReadFromJsonAsync<T>(json, cancellationToken)
            ?? throw new DroverApiException(response.StatusCode, "The server answered with nothing.");
    }

    #endregion
}
