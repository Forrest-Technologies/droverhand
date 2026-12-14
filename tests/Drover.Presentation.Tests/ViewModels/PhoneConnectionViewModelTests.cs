namespace Drover.Presentation.Tests.ViewModels;

public sealed class PhoneConnectionViewModelTests : IDisposable
{
    #region Private Fields

    private static readonly string path = $"/api/spaces/{Samples.Session().Spaces[0].Id}/phone-connections";

    private static readonly string[] callTools =
    [
        "Place a phone call",
        "Check a phone call",
        "Read a call transcript",
    ];

    private static readonly PhoneConnectionKindResponse[] kinds =
    [
        new("bland", "Bland", "Made in your Bland account, under API keys.", ["calls"], callTools),
    ];

    private static readonly PhoneConnectionKindResponse[] twoKinds =
    [
        new("bland", "Bland", "Made in your Bland account, under API keys.", ["calls"], callTools),
        new("other", "Other phone", "Made in your Other phone account.", ["calls", "sms"], callTools),
    ];

    private static readonly DateTimeOffset testedAt = new(2026, 11, 30, 12, 0, 0, TimeSpan.Zero);

    private readonly FakeServer server = new();

    #endregion

    #region Public Methods

    public void Dispose() => server.Dispose();

    [Fact]
    public async Task Connecting_masks_key_state_and_supports_test_replace_and_disconnect()
    {
        var key = SampleKey();
        var newKey = SampleKey();
        var model = Open();
        server.Answer("GET", path, new PhoneConnectionViewResponse([], kinds, true));
        server.Answer("POST", path, Pending());
        server.Answer("POST", $"{path}/bland/test", new PhoneConnectionTestResponse(true, null, "Connected to Bland.", Ready()));
        server.Answer("POST", $"{path}/bland/key", Pending());
        server.Answer("DELETE", $"{path}/bland", HttpStatusCode.NoContent);

        await model.Load();
        model.SummaryFacts().Should().Be("Place and check calls");
        model.OpenConnect();
        model.Kind.Should().Be("bland");
        model.Key = key;
        await model.ConnectAndTest();

        model.Editing.Should().BeFalse("a successful test closes the sheet");
        model.Key.Should().BeEmpty("the key is kept nowhere after it is saved");
        var connected = model.Connections.Should().ContainSingle().Subject;
        connected.HasKey.Should().BeTrue();
        connected.Status.Should().Be("ready");
        model.TestMessage.Should().Be("Connected to Bland.");

        await model.OpenReplacement(connected);
        model.Replacing.Should().Be(connected);
        model.NewKey.Should().BeEmpty();
        model.NewKey = newKey;
        await model.ReplaceKey();

        model.NewKey.Should().BeEmpty();
        model.Replacing.Should().BeNull();
        model.Connections.Should().ContainSingle().Which.Status.Should().Be("pending");
        model.Connections[0].TestedAt.Should().BeNull();

        server.Answer("POST", $"{path}/bland/test", new PhoneConnectionTestResponse(true, null, "Connected to Bland.", Ready()));
        await model.Test("bland");
        model.Connections[0].Status.Should().Be("ready");

        await model.OpenDisconnect(model.Connections[0]);
        model.Disconnecting.Should().NotBeNull();
        await model.Disconnect();
        model.Connections.Should().BeEmpty();
        model.Disconnecting.Should().BeNull();

        var keySent = server.Requests
            .Where(request => request.Body.Contains(key) || request.Body.Contains(newKey))
            .Select(request => (request.Method, request.Path))
            .ToList();
        keySent.Should().Equal(("POST", path), ("POST", $"{path}/bland/key"));
    }

    [Fact]
    public async Task Member_sees_read_only_state_without_mutation_actions()
    {
        var ready = Ready();
        var model = Open("member", [ready]);
        await model.Load();

        model.Connections.Should().ContainSingle();
        model.CanEdit.Should().BeFalse();
        model.CanConnect.Should().BeFalse();
        model.CanTest.Should().BeFalse();
        model.CanReplaceKey.Should().BeFalse();
        model.OpenConnect();
        model.Editing.Should().BeFalse();
        await model.OpenReplacement(ready);
        model.Replacing.Should().BeNull();
        await model.OpenDisconnect(ready);
        model.Disconnecting.Should().BeNull();
        await model.Test(ready.Kind);
        await model.ConnectAndTest();
        server.Requests.Should().ContainSingle().Which.Method.Should().Be("GET");
    }

    [Fact]
    public async Task Phone_setup_lists_the_tools_a_ready_provider_adds()
    {
        var pending = Pending();
        var model = Open(connections: [pending], availableKinds: twoKinds);
        await model.Load();

        model.OfferedTools.Should().BeEmpty("tools are not offered before a connection passes its test");
        model.ToolsFor(pending).Should().BeEmpty();
        model.SummaryFacts().Should().Be("Bland");
        model.AvailableKinds.Select(kind => kind.Kind).Should().Equal("other");

        var ready = Ready();
        server.Answer("POST", $"{path}/bland/test", new PhoneConnectionTestResponse(true, null, "Connected to Bland.", ready));
        await model.Test("bland");

        model.OfferedTools.Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");
        model.ToolsFor(model.Connections[0]).Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");
        model.ToolsForKind("bland").Should().Equal("Place a phone call", "Check a phone call", "Read a call transcript");
        model.SummaryFacts().Should().Be("Bland (3 tools)");
    }

    [Fact]
    public async Task Phone_calls_turned_off_shows_one_line_and_no_action()
    {
        var model = Open(connections: [Ready()], allowed: false);
        await model.Load();

        model.PhoneCallsAllowed.Should().BeFalse();
        model.SummaryFacts().Should().Be("Disabled by the server");
        model.OfferedTools.Should().BeEmpty();
        model.CanEdit.Should().BeFalse();
        model.CanConnect.Should().BeFalse();
        model.CanTest.Should().BeFalse();
        model.CanReplaceKey.Should().BeFalse();
    }

    [Fact]
    public async Task A_failed_test_keeps_the_connection_and_says_what_happened()
    {
        const string Message = "Bland refused that key. Check it in your Bland account, then paste it again.";
        var model = Open();
        server.Answer("GET", path, new PhoneConnectionViewResponse([], kinds, true));
        server.Answer("POST", path, Pending());
        var failed = Connection("failed") with { LastError = Message, TestedAt = testedAt };
        server.Answer("POST", $"{path}/bland/test", new PhoneConnectionTestResponse(false, "invalid_key", Message, failed));

        await model.Load();
        model.OpenConnect();
        model.Key = SampleKey();
        await model.ConnectAndTest();

        model.Editing.Should().BeTrue("the sheet stays open so the key can be fixed");
        model.Problem.Should().Be(Message);
        model.Connections.Should().ContainSingle().Which.Status.Should().Be("failed");
        model.Connections[0].LastError.Should().Be(Message);
        model.OfferedTools.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private PhoneConnectionViewModel Open(
        string role = "owner",
        IReadOnlyList<PhoneConnectionResponse>? connections = null,
        bool allowed = true,
        IReadOnlyList<PhoneConnectionKindResponse>? availableKinds = null)
    {
        var api = server.CreateApi();
        var session = new SessionState(api, new ShareInbox());
        session.Begin(Samples.Session(role));
        server.Answer("GET", path, new PhoneConnectionViewResponse(connections ?? [], availableKinds ?? kinds, allowed));
        return new(api, session, NullLogger<PhoneConnectionViewModel>.Instance);
    }

    private static PhoneConnectionResponse Connection(string status) =>
        new(
            "bland",
            "Bland",
            true,
            status,
            testedAt,
            status == "failed" ? "The key was refused." : null,
            ["calls"],
            status == "ready" ? callTools : []);

    private static PhoneConnectionResponse Pending() => Connection("pending") with { TestedAt = null, LastError = null };

    private static PhoneConnectionResponse Ready() => Connection("ready");

    private static string SampleKey() => Guid.NewGuid().ToString("N");

    #endregion
}
