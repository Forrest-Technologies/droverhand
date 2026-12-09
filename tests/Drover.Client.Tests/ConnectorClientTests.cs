namespace Drover.Client.Tests;

/// <summary>The typed client's calls for a person's own paired computers and the signed-in server origin.</summary>
public sealed class ConnectorClientTests
{
    #region Public Methods

    [Fact]
    public async Task Connector_calls_hit_the_expected_routes_and_read_contracts_back()
    {
        var spaceId = Guid.CreateVersion7();
        var connectorId = Guid.CreateVersion7();
        var pairedAt = new DateTimeOffset(2026, 12, 8, 10, 0, 0, TimeSpan.Zero);
        var lastSeenAt = new DateTimeOffset(2026, 12, 8, 12, 0, 0, TimeSpan.Zero);
        var expiresAt = new DateTimeOffset(2026, 12, 8, 12, 10, 0, TimeSpan.Zero);
        var expectedSummary = new ConnectorSummary(
            connectorId,
            "Sample laptop",
            "macos",
            "1.0.0",
            [new("site", "~/projects/site")],
            ["sample-agent"],
            AllowRoutines: true,
            AllowShared: false,
            Connected: true,
            lastSeenAt,
            pairedAt);
        var expectedPairing = new ConnectorPairingResponse(connectorId, "ABCD-EFGH-JKLM", expiresAt);
        var server = new RecordingHandler();
        var api = new DroverApi(Http(server)) { AntiforgeryToken = "xsrf" };

        server.Respond(HttpStatusCode.OK, new List<ConnectorSummary> { expectedSummary });
        var listed = await api.ListConnectors(spaceId, TestContext.Current.CancellationToken);
        listed.Should().ContainSingle();
        listed[0].Id.Should().Be(connectorId);
        listed[0].Name.Should().Be("Sample laptop");
        listed[0].Folders.Should().Equal([new ConnectorFolderItem("site", "~/projects/site")]);
        listed[0].AllowRoutines.Should().BeTrue();
        listed[0].AllowShared.Should().BeFalse();
        server.LastRequest.Should().Be((HttpMethod.Get, $"/api/spaces/{spaceId}/connectors", null, false));

        server.Respond(HttpStatusCode.Created, expectedPairing);
        var pairing = await api.CreateConnectorPairing(spaceId, TestContext.Current.CancellationToken);
        pairing.Should().Be(expectedPairing);
        server.LastRequest.Should().Be((HttpMethod.Post, $"/api/spaces/{spaceId}/connectors/pairing", "xsrf", false));

        server.Respond(HttpStatusCode.NoContent, string.Empty);
        await api.RemoveConnector(spaceId, connectorId, TestContext.Current.CancellationToken);
        server.LastRequest.Should().Be((HttpMethod.Delete, $"/api/spaces/{spaceId}/connectors/{connectorId}", "xsrf", false));
    }

    [Fact]
    public void Origin_uses_the_signed_in_server_origin_and_strips_any_trailing_slash()
    {
        var server = new RecordingHandler();
        var browserApi = new DroverApi(Http(server, "https://drover.example:8443/"));
        browserApi.Origin.Should().Be("https://drover.example:8443");

        var deviceApi = new DroverApi(
            Http(server, "https://drover.invalid/"),
            signedInOrigin: () => new Uri("https://home.example/"));
        deviceApi.Origin.Should().Be("https://home.example");
    }

    #endregion

    #region Private Methods

    private static HttpClient Http(HttpMessageHandler handler, string baseAddress = "https://drover.test/")
    {
        // One client per test, wired straight to the recording handler so no real socket opens.
#pragma warning disable RS0030
        return new(handler) { BaseAddress = new(baseAddress) };
#pragma warning restore RS0030
    }

    #endregion

    #region Nested Types

    private sealed class RecordingHandler : HttpMessageHandler
    {
        #region Private Fields

        private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

        private HttpStatusCode status = HttpStatusCode.OK;

        private string body = string.Empty;

        #endregion

        #region Properties

        public (HttpMethod Method, string Path, string? Antiforgery, bool HasBody) LastRequest { get; private set; }

        #endregion

        #region Public Methods

        public void Respond<T>(HttpStatusCode code, T payload)
        {
            status = code;
            body = payload is string text ? text : JsonSerializer.Serialize(payload, json);
        }

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var token = request.Headers.TryGetValues("X-XSRF-TOKEN", out var values) ? values.SingleOrDefault() : null;
            LastRequest = (request.Method, request.RequestUri!.AbsolutePath, token, request.Content is not null);
            var response = new HttpResponseMessage(status);
            if (status != HttpStatusCode.NoContent)
            {
                response.Content = new StringContent(body, Encoding.UTF8, "application/json");
            }

            return Task.FromResult(response);
        }

        #endregion
    }

    #endregion
}
