namespace Drover.Adapters.Tests.Phone;

/// <summary>
/// The Bland phone caller against recorded, hand-written answers of its documented API: offline, no real key, no real
/// call. The shared conformance suite runs against the same rig, and the tests below read what the adapter puts on the
/// wire and declares as capabilities.
/// </summary>
public sealed class BlandPhoneCallerTests : PhoneCallerConformance
{
    #region Rig

    protected override PhoneCallerRig Rig(PhoneCallerScenario scenario)
    {
        var fixture = scenario == PhoneCallerScenario.ValidKey ? "valid" : "invalid";
        var recorded = new RecordedHandler(RecordedFixture.Load("bland", fixture));
        var counting = new CountingCallsHandler(recorded);
        var provider = new BlandPhoneCallerProvider(new FixtureHttpClientFactory(counting));
        var key = TestKeys.Generate();
        var caller = provider.CreateClient(key);
        return new PhoneCallerRig(provider, caller, key, () => counting.CallsPlaced);
    }

    #endregion

    #region The Wire

    [Fact]
    public void Bland_provider_declares_calls_capability()
    {
        var handler = new RecordedHandler(RecordedFixture.Load("bland", "valid"));
        var provider = new BlandPhoneCallerProvider(new FixtureHttpClientFactory(handler));

        provider.Kind.Should().Be("bland");
        provider.DisplayName.Should().Be("Bland");
        provider.Capabilities.Should().Be(PhoneCapabilities.Calls);
        provider.Capabilities.HasFlag(PhoneCapabilities.Calls).Should().BeTrue();
        provider.Capabilities.HasFlag(PhoneCapabilities.Sms).Should().BeFalse();
        provider.Capabilities.HasFlag(PhoneCapabilities.Mms).Should().BeFalse();
    }

    [Fact]
    public async Task Bland_place_call_sends_authorization_header_and_maps_call_id()
    {
        var key = TestKeys.Generate();
        var handler = new RecordedHandler(RecordedFixture.Load("bland", "valid"));
        var caller = new BlandPhoneCallerProvider(new FixtureHttpClientFactory(handler)).CreateClient(key);

        var placed = await caller.PlaceCall(
            new PlacePhoneCallRequest("+14155552671", "Confirm the appointment.", Voice: "Karen", MaxDurationMinutes: 5, FirstSentence: "Hello, calling about the appointment."),
            TestContext.Current.CancellationToken);

        placed.CallId.Should().Be("call-fixture-1");
        placed.Status.Should().Be(PhoneCallStatus.Queued);

        var sent = handler.Requests.Should().ContainSingle().Subject;
        sent.Method.Should().Be(HttpMethod.Post);
        sent.Uri.AbsolutePath.Should().Be("/v1/calls");
        sent.Headers["Authorization"].Should().Be(key);
        var body = sent.Json;
        body.GetProperty("phone_number").GetString().Should().Be("+14155552671");
        body.GetProperty("task").GetString().Should().Be("Confirm the appointment.");
        body.GetProperty("voice").GetString().Should().Be("Karen");
        body.GetProperty("max_duration").GetInt32().Should().Be(5);
        body.GetProperty("first_sentence").GetString().Should().Be("Hello, calling about the appointment.");
    }

    [Fact]
    public async Task Bland_get_call_maps_status_summary_duration_and_transcripts()
    {
        var key = TestKeys.Generate();
        var handler = new RecordedHandler(RecordedFixture.Load("bland", "valid"));
        var caller = new BlandPhoneCallerProvider(new FixtureHttpClientFactory(handler)).CreateClient(key);

        var details = await caller.GetCall("call-fixture-1", TestContext.Current.CancellationToken);

        details.CallId.Should().Be("call-fixture-1");
        details.Status.Should().Be(PhoneCallStatus.Completed);
        details.Completed.Should().BeTrue();
        details.DurationSeconds.Should().Be(45);
        details.AnsweredBy.Should().Be("human");
        details.Summary.Should().Be("The person confirmed the appointment for Tuesday at ten.");
        details.Transcript.Should().HaveCount(2);
        details.Transcript[0].Speaker.Should().Be("assistant");
        details.Transcript[0].Text.Should().Be("Hello, I am calling about the appointment on Tuesday.");
        details.Transcript[0].SpokenAt.Should().Be(new DateTimeOffset(2026, 3, 2, 10, 0, 5, TimeSpan.Zero));
        details.Transcript[1].Speaker.Should().Be("user");
        details.Transcript[1].SpokenAt.Should().Be(new DateTimeOffset(2026, 3, 2, 10, 0, 47, TimeSpan.Zero));
    }

    [Fact]
    public async Task Bland_rate_limited_call_throws_rate_limited_without_placing_it()
    {
        var key = TestKeys.Generate();
        var recorded = new RecordedHandler(RecordedFixture.Load("bland", "busy"));
        var counting = new CountingCallsHandler(recorded);
        var caller = new BlandPhoneCallerProvider(new FixtureHttpClientFactory(counting)).CreateClient(key);

        var call = async () => await caller.PlaceCall(new PlacePhoneCallRequest("+14155552671", "Say hello."), TestContext.Current.CancellationToken);

        var thrown = (await call.Should().ThrowAsync<PhoneCallerException>()).Which;
        thrown.Failure.Should().Be(PhoneCallerFailure.RateLimited);
        thrown.Message.Should().NotContain(key);
        thrown.ToString().Should().NotContain(key);
        counting.CallsPlaced.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private sealed class CountingCallsHandler(RecordedHandler inner) : HttpMessageHandler
    {
        #region Private Fields

        private readonly HttpMessageInvoker invoker = new(inner, disposeHandler: false);

        #endregion

        #region Properties

        public int CallsPlaced { get; private set; }

        #endregion

        #region Overrides

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var response = await invoker.SendAsync(request, cancellationToken);

            if (request.Method == HttpMethod.Post
                && request.RequestUri!.AbsolutePath.EndsWith("/calls", StringComparison.Ordinal)
                && (int)response.StatusCode < 300)
            {
                CallsPlaced++;
            }

            return response;
        }

        #endregion
    }

    #endregion
}
