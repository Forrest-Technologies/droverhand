namespace Drover.Adapters.Tests;

/// <summary>The Expo channel against scripted Expo answers, offline. No live push leaves the test.</summary>
public sealed class ExpoPushChannelTests
{
    #region Private Fields

    private const string Token = "ExponentPushToken[sample-device-1]";

    #endregion

    #region Delivery

    [Fact]
    public async Task An_accepted_wake_posts_only_to_the_fixed_send_address_with_a_generic_alert()
    {
        var handler = new RecordingExpoHandler("""{"data":{"status":"ok","id":"ticket-1"}}""");
        var channel = Channel(handler);

        var result = await channel.Send(Token, TestContext.Current.CancellationToken);

        result.Should().Be(new ExpoPushSendResult(PushOutcome.Delivered, "ticket-1"));
        handler.Address.Should().Be(ExpoPushChannel.SendAddress);
        handler.Authorization.Should().BeNull("delivery is token-only");
        using var body = JsonDocument.Parse(handler.Body!);
        body.RootElement.GetProperty("to").GetString().Should().Be(Token);
        body.RootElement.GetProperty("title").GetString().Should().Be(ExpoPushChannel.AlertTitle);
        body.RootElement.GetProperty("body").GetString().Should().Be(ExpoPushChannel.AlertBody);
        body.RootElement.GetProperty("data").EnumerateObject().Select(property => property.Name).Should().Equal("kind");
        body.RootElement.GetProperty("data").GetProperty("kind").GetString().Should().Be("wake");
        body.RootElement.EnumerateObject().Select(property => property.Name)
            .Should().BeEquivalentTo(["to", "title", "body", "sound", "priority", "data"]);
        handler.Body.Should().NotContain("thread");
        handler.Body.Should().NotContain("user");
    }

    [Fact]
    public async Task A_device_expo_will_never_deliver_to_is_gone()
    {
        var handler = new RecordingExpoHandler(
            """{"data":{"status":"error","message":"gone","details":{"error":"DeviceNotRegistered"}}}""");
        var channel = Channel(handler);

        (await channel.Send(Token, TestContext.Current.CancellationToken)).Outcome.Should().Be(PushOutcome.SubscriptionGone);
    }

    [Fact]
    public async Task A_busy_expo_is_tried_again_later()
    {
        var handler = new ScriptedHandler((_, _, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.TooManyRequests)));
        var channel = Channel(handler);

        (await channel.Send(Token, TestContext.Current.CancellationToken)).Outcome.Should().Be(PushOutcome.RetryLater);
    }

    [Fact]
    public async Task A_malformed_token_is_gone_and_nothing_is_sent()
    {
        var handler = new RecordingExpoHandler("""{"data":{"status":"ok","id":"ticket-1"}}""");
        var channel = Channel(handler);

        (await channel.Send("not-a-token", TestContext.Current.CancellationToken)).Outcome.Should().Be(PushOutcome.SubscriptionGone);
        handler.Body.Should().BeNull();
    }

    [Fact]
    public async Task Receipts_are_read_from_the_fixed_receipt_address()
    {
        var handler = new RecordingExpoHandler(
            """{"data":{"ticket-1":{"status":"ok"},"ticket-2":{"status":"error","details":{"error":"DeviceNotRegistered"}}}}""");
        var channel = Channel(handler);

        var receipts = await channel.ReadReceipts(["ticket-1", "ticket-2"], TestContext.Current.CancellationToken);

        handler.Address.Should().Be(ExpoPushChannel.ReceiptAddress);
        receipts.Should().Equal(
            new ExpoPushReceipt("ticket-1", PushOutcome.Delivered),
            new ExpoPushReceipt("ticket-2", PushOutcome.SubscriptionGone));
    }

    [Fact]
    public async Task Cancellation_throws_and_is_not_an_outcome()
    {
        var channel = Channel(new RecordingExpoHandler("""{"data":{"status":"ok","id":"ticket-1"}}"""));
        using var cancelled = new CancellationTokenSource();
        await cancelled.CancelAsync();

        var send = () => channel.Send(Token, cancelled.Token);

        await send.Should().ThrowAsync<OperationCanceledException>();
    }

    [Theory]
    [InlineData("ExponentPushToken[abc_DEF-1]", true)]
    [InlineData("ExpoPushToken[abc]", true)]
    [InlineData("ExponentPushToken[]", false)]
    [InlineData("ExponentPushToken[abc!]", false)]
    [InlineData("short", false)]
    public void Only_a_well_formed_expo_token_is_accepted(string token, bool accepted) =>
        ExpoPushTokens.IsWellFormed(token).Should().Be(accepted);

    #endregion

    #region Private Methods

    private static ExpoPushChannel Channel(HttpMessageHandler handler) =>
        new(new FixtureHttpClientFactory(handler).CreateClient("expo"), NullLogger<ExpoPushChannel>.Instance);

    #endregion

    #region Nested Types

    private sealed class RecordingExpoHandler(string answer) : HttpMessageHandler
    {
        #region Properties

        public Uri? Address { get; private set; }

        public string? Body { get; private set; }

        public string? Authorization { get; private set; }

        #endregion

        #region Overrides

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            Address = request.RequestUri;
            Authorization = request.Headers.Authorization?.ToString();
            Body = request.Content is null ? null : await request.Content.ReadAsStringAsync(cancellationToken);
            return ScriptedHandler.Json(HttpStatusCode.OK, answer);
        }

        #endregion
    }

    #endregion
}
