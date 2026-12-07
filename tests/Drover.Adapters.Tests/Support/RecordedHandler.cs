namespace Drover.Adapters.Tests.Support;

/// <summary>A request as the adapter sent it, kept so a test can look at the wire.</summary>
public sealed record SentRequest(HttpMethod Method, Uri Uri, IReadOnlyDictionary<string, string> Headers, string Body)
{
    /// <summary>The JSON body, or an empty object when the request had none.</summary>
    public JsonElement Json => string.IsNullOrEmpty(Body) ? default : JsonElement.Parse(Body);

    /// <summary>The body as sent, for binary bodies such as Connect frames or file bytes.</summary>
    public byte[] Bytes { get; init; } = [];

    /// <summary>The content headers, such as Content-Type, which the request headers leave out.</summary>
    public IReadOnlyDictionary<string, string> ContentHeaders { get; init; } = new Dictionary<string, string>();
}

/// <summary>
/// Serves a fixture instead of the network. Each exchange answers once, in order; when every match has been used,
/// the last one repeats, which is how a failing endpoint behaves.
/// </summary>
public sealed class RecordedHandler(RecordedFixture fixture) : HttpMessageHandler
{
    #region Private Fields

    private readonly List<RecordedExchange> unused = [.. fixture.Exchanges];

    private readonly object gate = new();

    #endregion

    #region Properties

    public List<SentRequest> Requests { get; } = [];

    #endregion

    #region Public Methods

    /// <summary>The requests seen so far, in the shape the conformance suite reads.</summary>
    public IReadOnlyList<WireRequest> Wire()
    {
        lock (gate)
        {
            return [.. Requests.Select(request => new WireRequest(request.Method.Method, request.Uri, request.Body))];
        }
    }

    /// <summary>
    /// The requests seen so far as the sandbox suite reads them: the method and path without the host, and whether
    /// the call could change anything, which for an HTTP adapter is every method but GET.
    /// </summary>
    public IReadOnlyList<SandboxCall> Calls()
    {
        lock (gate)
        {
            return [.. Requests.Select(request => SandboxCallOf(request.Method, request.Uri))];
        }
    }

    public static SandboxCall SandboxCallOf(HttpMethod method, Uri uri) =>
        new($"{method.Method} {uri.AbsolutePath}", method != HttpMethod.Get);

    #endregion

    #region Interface Implementations

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var bytes = request.Content is null ? [] : await request.Content.ReadAsByteArrayAsync(cancellationToken);
        var headers = request.Headers.ToDictionary(header => header.Key, header => string.Join(',', header.Value));
        var contentHeaders = request.Content?.Headers.ToDictionary(header => header.Key, header => string.Join(',', header.Value)) ?? [];

        lock (gate)
        {
            Requests.Add(new SentRequest(request.Method, request.RequestUri!, headers, Encoding.UTF8.GetString(bytes))
            {
                Bytes = bytes,
                ContentHeaders = contentHeaders,
            });
        }

        var exchange = Take(request) ?? throw new InvalidOperationException(
            $"The fixture has no response for {request.Method} {request.RequestUri!.AbsolutePath}.");

        var response = new HttpResponseMessage((HttpStatusCode)exchange.Status)
        {
            Content = exchange switch
            {
                { Bytes: { } binary } => new StreamContent(new NonSeekableStream(new MemoryStream(binary))),
                { ContentType: "text/event-stream" } =>
                    new StreamContent(new NonSeekableStream(new MemoryStream(Encoding.UTF8.GetBytes(exchange.Body)))),
                _ => new StringContent(exchange.Body, Encoding.UTF8, exchange.ContentType),
            },
        };

        response.Content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue(exchange.ContentType);

        foreach (var header in exchange.ResolveHeaders(DateTimeOffset.UtcNow))
        {
            response.Headers.TryAddWithoutValidation(header.Key, header.Value);
        }

        return response;
    }

    #endregion

    #region Private Methods

    private RecordedExchange? Take(HttpRequestMessage request)
    {
        lock (gate)
        {
            var next = unused.FirstOrDefault(exchange => exchange.Matches(request));

            if (next is not null)
            {
                unused.Remove(next);

                return next;
            }

            return fixture.Exchanges.LastOrDefault(exchange => exchange.Matches(request));
        }
    }

    #endregion
}
