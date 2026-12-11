namespace Drover.Connector.Tests;

/// <summary>
/// The server's <c>/api/connector/*</c> routes, in process, as far as a connector sees them: it hands out tokens,
/// keeps every state sent, hands queued jobs to claims, and records output and results.
/// </summary>
public sealed class FakeServer : HttpMessageHandler
{
    #region Private Fields

    private readonly ConcurrentQueue<ConnectorJobAssignment> queued = new();

    private readonly ConcurrentDictionary<Guid, TaskCompletionSource<ConnectorJobResultRequest>> results = new();

    private int refreshes;

    private int claimed;

    private int busy;

    private int mostBusy;

    private int claimsToDrop;

    #endregion

    #region Constants

    public static readonly Uri Origin = new("http://127.0.0.1:5999");

    #endregion

    #region Properties

    public bool Removed { get; set; }

    public bool OutputGone { get; set; }

    public long ExpiresIn { get; set; } = 600;

    public int Refreshes => refreshes;

    public int MostAtOnce => mostBusy;

    /// <summary>How many of the next claims fail as a dropped connection does, before any job is handed out.</summary>
    public int ClaimsToDrop
    {
        get => Volatile.Read(ref claimsToDrop);
        set => Volatile.Write(ref claimsToDrop, value);
    }

    public bool RemovedSelf { get; private set; }

    public ConcurrentQueue<ConnectorStateRequest> States { get; } = new();

    public ConcurrentQueue<ConnectorJobOutputRequest> Outputs { get; } = new();

    #endregion

    #region Public Methods

    public HttpClient Client() => ConnectorHttp.Create(Origin, this);

    /// <summary>Queues a job and returns the task its result completes.</summary>
    public Task<ConnectorJobResultRequest> Queue(string kind, object request, bool unattended = false, bool shared = false)
    {
        var job = new ConnectorJobAssignment(
            Guid.NewGuid(),
            Guid.NewGuid(),
            kind,
            JsonSerializer.SerializeToElement(request),
            unattended,
            shared,
            DateTimeOffset.UtcNow.AddSeconds(45));
        var result = new TaskCompletionSource<ConnectorJobResultRequest>(TaskCreationOptions.RunContinuationsAsynchronously);
        results[job.Id] = result;
        queued.Enqueue(job);
        return result.Task;
    }

    public bool HasResult(Task<ConnectorJobResultRequest> job) => job.IsCompleted;

    #endregion

    #region Overrides

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var path = request.RequestUri!.AbsolutePath;

        if (path == "/api/connector/pair")
        {
            return Ok(Tokens(paired: true));
        }

        if (path == "/api/connector/refresh")
        {
            Interlocked.Increment(ref refreshes);
            return Removed ? new HttpResponseMessage(HttpStatusCode.Unauthorized) : Ok(Tokens(paired: false));
        }

        if (Removed || request.Headers.Authorization?.Parameter is not { Length: > 0 })
        {
            return new HttpResponseMessage(HttpStatusCode.Unauthorized);
        }

        return (request.Method.Method, path) switch
        {
            ("PUT", "/api/connector/state") => await State(request, cancellationToken),
            ("DELETE", "/api/connector") => RemoveSelf(),
            ("POST", "/api/connector/jobs/claim") => await Claim(cancellationToken),
            ("POST", var job) when job.EndsWith("/heartbeat", StringComparison.Ordinal) => Ok(new ConnectorJobHeartbeatResponse(false)),
            ("POST", var job) when job.EndsWith("/output", StringComparison.Ordinal) => await Output(request, cancellationToken),
            ("POST", var job) when job.EndsWith("/result", StringComparison.Ordinal) => await Result(request, job, cancellationToken),
            _ => new HttpResponseMessage(HttpStatusCode.NotFound),
        };
    }

    #endregion

    #region Routes

    private async Task<HttpResponseMessage> State(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        States.Enqueue((await request.Content!.ReadFromJsonAsync<ConnectorStateRequest>(JsonSerializerOptions.Web, cancellationToken))!);
        return new HttpResponseMessage(HttpStatusCode.NoContent);
    }

    private HttpResponseMessage RemoveSelf()
    {
        RemovedSelf = true;
        return new HttpResponseMessage(HttpStatusCode.NoContent);
    }

    private async Task<HttpResponseMessage> Claim(CancellationToken cancellationToken)
    {
        if (Interlocked.Decrement(ref claimsToDrop) >= 0)
        {
            throw new HttpRequestException("The sample connection was dropped.");
        }

        Interlocked.Exchange(ref claimsToDrop, 0);

        for (var wait = 0; wait < 20; wait++)
        {
            if (queued.TryDequeue(out var job))
            {
                Interlocked.Increment(ref claimed);
                var now = Interlocked.Increment(ref busy);
                InterlockedMax(ref mostBusy, now);
                return Ok(job);
            }

            await Task.Delay(10, cancellationToken);
        }

        return new HttpResponseMessage(HttpStatusCode.NoContent);
    }

    private async Task<HttpResponseMessage> Output(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        if (OutputGone)
        {
            return new HttpResponseMessage(HttpStatusCode.Gone);
        }

        Outputs.Enqueue((await request.Content!.ReadFromJsonAsync<ConnectorJobOutputRequest>(JsonSerializerOptions.Web, cancellationToken))!);
        return new HttpResponseMessage(HttpStatusCode.NoContent);
    }

    private async Task<HttpResponseMessage> Result(HttpRequestMessage request, string path, CancellationToken cancellationToken)
    {
        var id = Guid.Parse(path.Split('/')[4]);
        var body = (await request.Content!.ReadFromJsonAsync<ConnectorJobResultRequest>(JsonSerializerOptions.Web, cancellationToken))!;
        Interlocked.Decrement(ref busy);
        results[id].TrySetResult(body);
        return new HttpResponseMessage(HttpStatusCode.NoContent);
    }

    #endregion

    #region Private Methods

    private object Tokens(bool paired) => paired
        ? new
        {
            tokenType = "Bearer",
            accessToken = $"access-{Guid.NewGuid():N}",
            expiresIn = ExpiresIn,
            refreshToken = $"refresh-{Guid.NewGuid():N}",
            connectorId = Guid.NewGuid(),
            connectorName = "Test laptop",
            accountName = "Sample person",
            spaceName = "Sample space",
        }
        : new { tokenType = "Bearer", accessToken = $"access-{Guid.NewGuid():N}", expiresIn = ExpiresIn, refreshToken = $"refresh-{Guid.NewGuid():N}" };

    private static HttpResponseMessage Ok(object body) =>
        new(HttpStatusCode.OK) { Content = JsonContent.Create(body, options: JsonSerializerOptions.Web) };

    private static void InterlockedMax(ref int target, int value)
    {
        int current;

        while (value > (current = Volatile.Read(ref target)))
        {
            Interlocked.CompareExchange(ref target, value, current);
        }
    }

    #endregion
}
