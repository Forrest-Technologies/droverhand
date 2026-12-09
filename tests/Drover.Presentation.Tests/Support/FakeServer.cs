namespace Drover.Presentation.Tests.Support;

/// <summary>
/// Stands in for the server. Each test says what an address answers; every request made is kept so a test
/// can assert what the screen sent. An address with no answer is a 404, as on the real server.
/// </summary>
public sealed class FakeServer : HttpMessageHandler
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private const string ClientName = "fake-server";

    private const string PageSuffix = "/messages/page";

    private readonly Dictionary<string, Func<HttpResponseMessage>> answers = [];

    private readonly Dictionary<string, (TaskCompletionSource Gate, TaskCompletionSource<CancellationToken>? Arrived)>
        holds = [];

    private readonly HashSet<string> uncancellable = [];

    private ServiceProvider? clients;

    #endregion

    #region Properties

    public List<(string Method, string Path, string Body)> Requests { get; } = [];

    /// <summary>Every request's method and address with its query, in order, for a test that checks what a query carried.</summary>
    public List<string> Addresses { get; } = [];

    /// <summary>The antiforgery token each request carried, by request, or null when it carried none.</summary>
    public List<string?> AntiforgeryTokens { get; } = [];

    /// <summary>When set, every request fails as it does when the server cannot be reached.</summary>
    public bool Unreachable { get; set; }

    #endregion

    #region Public Methods

    public FakeServer Answer<T>(string method, string path, T body, HttpStatusCode status = HttpStatusCode.OK)
    {
        answers[$"{method} {path}"] = () => new(status) { Content = JsonContent.Create(body, options: json) };
        return this;
    }

    /// <summary>Answers the address with each body in turn, then with the last one for every later request.</summary>
    public FakeServer AnswerInTurn<T>(string method, string path, params T[] bodies)
    {
        var next = new Queue<T>(bodies);
        answers[$"{method} {path}"] = () => new(HttpStatusCode.OK)
        {
            Content = JsonContent.Create(next.Count > 1 ? next.Dequeue() : next.Peek(), options: json),
        };
        return this;
    }

    public FakeServer Answer(string method, string path, HttpStatusCode status)
    {
        answers[$"{method} {path}"] = () => new(status);
        return this;
    }

    /// <summary>Answers the address with bytes of the given type, as the server sends a picture.</summary>
    public FakeServer AnswerBytes(string method, string path, byte[] body, string contentType)
    {
        answers[$"{method} {path}"] = () => new(HttpStatusCode.OK) { Content = new ByteArrayContent(body) { Headers = { ContentType = new(contentType) } } };
        return this;
    }

    /// <summary>Answers the address with text to keep as a file, named as the server names a download.</summary>
    public FakeServer AnswerFile(string method, string path, string text, string contentType, string fileName)
    {
        answers[$"{method} {path}"] = () => new(HttpStatusCode.OK)
        {
            Content = new StringContent(text, Encoding.UTF8, contentType)
            {
                Headers = { ContentDisposition = new("attachment") { FileNameStar = fileName } },
            },
        };
        return this;
    }

    /// <summary>
    /// Holds every request to the address until the test completes what this returns, so a screen can be seen while it
    /// waits for the server. A held request ends at once when its caller cancels it, unless
    /// <paramref name="ignoreCancellation"/> says the answer is already on its way and cannot be called back.
    /// If given, <paramref name="arrived"/> receives the cancellation token when the first request reaches the hold.
    /// </summary>
    public TaskCompletionSource Hold(
        string method,
        string path,
        bool ignoreCancellation = false,
        TaskCompletionSource<CancellationToken>? arrived = null)
    {
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        holds[$"{method} {path}"] = (gate, arrived);

        if (ignoreCancellation)
        {
            uncancellable.Add($"{method} {path}");
        }

        return gate;
    }

    /// <summary>
    /// Fails every request to the address the way the client's own time limit ends one: cancelled, because of a
    /// timeout, while the screen that asked is still open.
    /// </summary>
    public FakeServer TimeOut(string method, string path)
    {
        answers[$"{method} {path}"] = () => throw new TaskCanceledException("The request ran past the client's time limit.", new TimeoutException());
        return this;
    }

    /// <summary>
    /// Answers the address with a web page and success, as a proxy in front of the server sometimes does, so a screen
    /// that asked for data gets something it cannot read.
    /// </summary>
    public FakeServer AnswerPage(string method, string path)
    {
        answers[$"{method} {path}"] = () => new(HttpStatusCode.OK) { Content = new StringContent("<!DOCTYPE html><title>Sample proxy page</title>", Encoding.UTF8, "text/html") };
        return this;
    }

    /// <summary>Fails every request to the address with the given exception, for a failure no screen expects.</summary>
    public FakeServer Fail(string method, string path, Exception failure)
    {
        answers[$"{method} {path}"] = () => throw failure;
        return this;
    }

    /// <summary>Answers the way the server does when it refuses: a problem document with a sentence as its title.</summary>
    public FakeServer Refuse(string method, string path, HttpStatusCode status, string title)
    {
        answers[$"{method} {path}"] = () => new(status)
        {
            Content = new StringContent(JsonSerializer.Serialize(new { title, status = (int)status }), Encoding.UTF8, "application/problem+json"),
        };
        return this;
    }

    /// <summary>
    /// Answers the address with an event stream the test writes to while the screen reads it. The stream stays
    /// open until the test ends it, as a run's stream does while the run is working.
    /// </summary>
    public LiveEvents Stream(string path)
    {
        var live = new LiveEvents();
        answers[$"GET {path}"] = () => new(HttpStatusCode.OK) { Content = live.ToContent() };
        return live;
    }

    public IEnumerable<string> Sent(string method, string path) =>
        Requests.Where(request => request.Method == method && request.Path == path).Select(request => request.Body);

    /// <summary>
    /// A client whose every request lands here. It comes from the client factory, as every client in Drover
    /// does, with this fake as the one handler behind it.
    /// </summary>
    public DroverApi CreateApi(
        StreamPresence? presence = null,
        TimeProvider? timeProvider = null,
        Func<Uri?>? signedInOrigin = null)
    {
        clients ??= new ServiceCollection()
            .AddHttpClient(ClientName)
            .ConfigurePrimaryHttpMessageHandler(() => this)
            .Services
            .BuildServiceProvider();
        var client = clients.GetRequiredService<IHttpClientFactory>().CreateClient(ClientName);
        client.BaseAddress = new("https://drover.test/");
        if (timeProvider is not null)
        {
            client.Timeout = Timeout.InfiniteTimeSpan;
        }

        return new(client, presence, timeProvider, signedInOrigin);
    }

    #endregion

    #region Interface Implementations

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            clients?.Dispose();
        }

        base.Dispose(disposing);
    }

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var body = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellationToken);
        Requests.Add((request.Method.Method, request.RequestUri!.AbsolutePath, body));
        Addresses.Add($"{request.Method.Method} {request.RequestUri.PathAndQuery}");
        AntiforgeryTokens.Add(request.Headers.TryGetValues("X-XSRF-TOKEN", out var tokens) ? tokens.Single() : null);

        if (Unreachable)
        {
            throw new HttpRequestException("The server cannot be reached.");
        }

        var exact = $"{request.Method.Method} {request.RequestUri.PathAndQuery}";
        var asked = answers.ContainsKey(exact) || holds.ContainsKey(exact)
            ? exact : $"{request.Method.Method} {request.RequestUri.AbsolutePath}";
        var paged = !answers.ContainsKey(asked) && asked.EndsWith(PageSuffix, StringComparison.Ordinal);
        var held = paged ? asked[..^"/page".Length] : asked;

        if (holds.TryGetValue(held, out var hold))
        {
            hold.Arrived?.TrySetResult(cancellationToken);
            await (uncancellable.Contains(held) ? hold.Gate.Task : hold.Gate.Task.WaitAsync(cancellationToken));
        }

        if (!answers.TryGetValue(held, out var answer))
        {
            return new(HttpStatusCode.NotFound);
        }

        return paged ? await PageOf(answer(), request.RequestUri, cancellationToken) : answer();
    }

    #endregion

    #region Conversation Pages

    // The person's message that opens the turn the index stands in, never more than the server reaches back from the
    // end of the page.
    private static int TurnStart(List<MessageResponse> placed, int index, int end)
    {
        var floor = Math.Max(0, end - ConversationPages.MostMessages);
        while (index > floor && index < placed.Count && placed[index].Role != "user")
        {
            index--;
        }

        return index;
    }

    // A thread's messages answer its pages too, cut as the server cuts them, so a test says what a conversation holds
    // once and the screen may read it whole or a page at a time.
    private static async Task<HttpResponseMessage> PageOf(HttpResponseMessage whole, Uri address, CancellationToken cancellationToken)
    {
        if (whole.StatusCode is not HttpStatusCode.OK || whole.Content.Headers.ContentType?.MediaType != "application/json")
        {
            return whole;
        }

        var messages = await whole.Content.ReadFromJsonAsync<List<MessageResponse>>(json, cancellationToken) ?? [];
        var query = HttpUtility.ParseQueryString(address.Query);
        Guid? Cursor(string name) => Guid.TryParse(query[name], out var id) ? id : null;
        var (before, from, around) = (Cursor("before"), Cursor("from"), Cursor("around"));
        var limit = int.TryParse(query["limit"], CultureInfo.InvariantCulture, out var asked) ? asked : 50;
        List<MessageResponse> placed = [.. messages.Where(message => message.Position is not null)];
        List<MessageResponse> pending = [.. messages.Where(message => message.Position is null)];
        var cursor = (before ?? from ?? around) is { } named ? placed.FindIndex(message => message.Id == named) : placed.Count;
        if (cursor < 0)
        {
            return new(HttpStatusCode.NotFound);
        }

        var first = from is not null ? cursor
            : around is not null ? TurnStart(placed, cursor, cursor + 1)
            : TurnStart(placed, Math.Max(0, cursor - Math.Min(limit, ConversationPages.MostMessages)), cursor);
        var end = before is null ? placed.Count : cursor;
        List<MessageResponse> page = [.. placed.Skip(first).Take(end - first), .. before is null ? pending : []];
        var earlier = first > 0;
        return new(HttpStatusCode.OK) { Content = JsonContent.Create(new MessagePageResponse(page, earlier), options: json) };
    }

    #endregion
}
