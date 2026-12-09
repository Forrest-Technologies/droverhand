namespace Drover.Server.Tests;

/// <summary>
/// Proves the server never opens an outbound HTTP connection during a connector job: every request is initiated by the
/// connector itself.
/// </summary>
public sealed class ConnectorOutboundTests(PostgresServer postgres) : ConnectorTestBase(postgres)
{
    #region Private Fields

    private readonly OutboundRecorder recorder = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IHttpMessageHandlerBuilderFilter>(recorder);

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_server_makes_no_outbound_request_during_a_job()
    {
        using var diagnosticCapture = new HttpDiagnosticCapture();

        var owner = await SeedPerson("outbound-owner");
        var member = await SignIn(owner.Email, owner.Password);
        var paired = await PairConnector(member, owner.SpaceId, name: "Outbound Check Mac");

        using (var stateResponse = await SendState(
            paired.AccessToken,
            new ConnectorStateRequest([new("site", "/Users/sam/site")], [], "1.0.0", false, false)))
        {
            stateResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var broker = Services.GetRequiredService<ConnectorBroker>();
        var call = await SeedConnectorCall(owner.SpaceId, owner.UserId);

        var waitEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        broker.OnJobWaitEntered = () => waitEntered.TrySetResult();

        var runTask = broker.RunJob(
            call,
            paired.ConnectorId,
            ConnectorJobKind.Run,
            JsonElement.Parse("""{"command":"echo outbound-zero"}"""),
            Token);
        await waitEntered.Task.WaitAsync(TimeSpan.FromSeconds(5), Token);

        var connectorClient = NewConnectorClient(paired.AccessToken);

        using var claimResponse = await connectorClient.PostAsync("/api/connector/jobs/claim", content: null, Token);
        claimResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var assignment = (await claimResponse.Content.ReadFromJsonAsync<ConnectorJobAssignment>(Token))!;

        using (var heartbeatResponse = await connectorClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/heartbeat",
            new ConnectorJobHeartbeatRequest(assignment.ClaimId),
            Token))
        {
            heartbeatResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        }

        using (var outputResponse = await connectorClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/output",
            new ConnectorJobOutputRequest(assignment.ClaimId, ToolOutputChunk.Stdout, "ok\n"),
            Token))
        {
            outputResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        using (var resultResponse = await connectorClient.PostAsJsonAsync(
            $"/api/connector/jobs/{assignment.Id}/result",
            new ConnectorJobResultRequest(assignment.ClaimId, JsonElement.Parse("""{"exitCode":0}""")),
            Token))
        {
            resultResponse.StatusCode.Should().Be(HttpStatusCode.NoContent);
        }

        var outcome = await runTask.WaitAsync(TimeSpan.FromSeconds(5), Token);
        outcome.Result.GetProperty("exitCode").GetInt32().Should().Be(0);

        recorder.Requests.Should().BeEmpty("the server must make zero outbound HttpClientFactory requests during a connector job");
        diagnosticCapture.Requests.Should().BeEmpty("the server must make zero outbound SocketsHttpHandler requests during a connector job");

        // Confirm structurally that no connector service, broker, hub, or repository depends on HttpClient or IHttpClientFactory.
        Type[] connectorTypes =
        [
            typeof(ConnectorBroker),
            typeof(ConnectorHub),
            typeof(ConnectorService),
            typeof(ConnectorJobRepository),
            typeof(ConnectorRepository),
        ];

        foreach (var type in connectorTypes)
        {
            var parameterTypes = type.GetConstructors().SelectMany(ctor => ctor.GetParameters()).Select(param => param.ParameterType);
            parameterTypes.Should().NotContain(typeof(HttpClient));
            parameterTypes.Should().NotContain(typeof(IHttpClientFactory));
        }
    }

    #endregion

    #region Nested Types

    private sealed class OutboundRecorder : IHttpMessageHandlerBuilderFilter
    {
        #region Properties

        public ConcurrentQueue<string> Requests { get; } = new();

        #endregion

        #region Interface Implementations

        public Action<HttpMessageHandlerBuilder> Configure(Action<HttpMessageHandlerBuilder> next) =>
            builder =>
            {
                next(builder);
                builder.AdditionalHandlers.Add(new RecordingHandler(Requests));
            };

        #endregion
    }


    private sealed class RecordingHandler(ConcurrentQueue<string> requests) : DelegatingHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            requests.Enqueue($"{request.Method} {request.RequestUri}");
            return base.SendAsync(request, cancellationToken);
        }
    }


    private sealed class HttpDiagnosticCapture : IDisposable, IObserver<DiagnosticListener>, IObserver<KeyValuePair<string, object?>>
    {
        #region Private Fields

        private readonly IDisposable allListeners;

        private readonly ConcurrentBag<IDisposable> subscriptions = [];

        #endregion

        #region Constructors

        public HttpDiagnosticCapture()
        {
            allListeners = DiagnosticListener.AllListeners.Subscribe(this);
        }

        #endregion

        #region Properties

        public ConcurrentQueue<string> Requests { get; } = new();

        #endregion

        #region Interface Implementations

        public void OnNext(DiagnosticListener value)
        {
            if (value.Name == "HttpHandlerDiagnosticListener")
            {
                subscriptions.Add(value.Subscribe(this));
            }
        }

        public void OnNext(KeyValuePair<string, object?> value)
        {
            if (value.Key != "System.Net.Http.HttpRequestOut.Start")
            {
                return;
            }

            var request = value.Value?.GetType().GetProperty("Request")?.GetValue(value.Value) as HttpRequestMessage;

            // Ignore Microsoft.Testing.Platform's own background telemetry if active in the test runner process.
            if (request?.RequestUri?.Host.Equals("dc.services.visualstudio.com", StringComparison.OrdinalIgnoreCase) == true)
            {
                return;
            }

            Requests.Enqueue(request is null ? value.Key : $"{request.Method} {request.RequestUri}");
        }

        public void OnCompleted()
        {
        }

        public void OnError(Exception error)
        {
        }

        public void Dispose()
        {
            allListeners.Dispose();

            foreach (var subscription in subscriptions)
            {
                subscription.Dispose();
            }
        }

        #endregion
    }

    #endregion
}
