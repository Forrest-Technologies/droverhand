namespace Drover.Adapters.Conformance.Push;

/// <summary>How Expo answers a send in a scenario. The adapter's test turns each into Expo's real answer.</summary>
public enum ExpoPushSendAnswer
{
    Accepted,
    Gone,
    TooManyRequests,
    Unavailable,
    Refused,
    Malformed,
    Unreachable,

    /// <summary>This server's outbound policy refuses the address before any request leaves.</summary>
    Blocked,
}


/// <summary>How Expo answers a receipt request. The adapter's test turns each into Expo's real answer.</summary>
public enum ExpoPushReceiptAnswer
{
    Delivered,
    Gone,
    Mixed,
    Pending,
    Unavailable,
    Malformed,
    Unreachable,

    /// <summary>This server's outbound policy refuses the address before any request leaves.</summary>
    Blocked,
}


/// <summary>What reached Expo: the address, the headers, and the JSON body.</summary>
public sealed record ReceivedExpoPush(Uri Address, IReadOnlyDictionary<string, string> Headers, string Payload);


/// <summary>A channel aimed at Expo answering as asked, a token it can address, and what Expo received.</summary>
public sealed record ExpoPushRig(
    IExpoPushChannel Channel,
    string Token,
    Func<IReadOnlyList<ReceivedExpoPush>> Received);


/// <summary>
/// A channel aimed at Expo's receipt address answering as asked, the tickets asked about, and what Expo received.
/// </summary>
public sealed record ExpoPushReceiptRig(
    IExpoPushChannel Channel,
    IReadOnlyList<string> TicketIds,
    Func<IReadOnlyList<ReceivedExpoPush>> Received);


/// <summary>
/// What every <see cref="IExpoPushChannel"/> must do. An adapter inherits this class and builds a rig for each answer.
/// The suite holds the promises the design rests on: Expo is told a generic wake and the device token, and nothing
/// about the person, the thread, the server, or the message; a gone device is gone; a busy or unreachable Expo is
/// tried later; missing receipts stay pending.
/// </summary>
public abstract class ExpoPushChannelConformance
{
    #region Constants

    /// <summary>The only send address an Expo channel may post to.</summary>
    public static readonly Uri SendAddress = new("https://exp.host/--/api/v2/push/send");

    /// <summary>The only receipt address an Expo channel may post to.</summary>
    public static readonly Uri ReceiptAddress = new("https://exp.host/--/api/v2/push/getReceipts");

    /// <summary>A ticket Expo accepted and later reported delivered.</summary>
    public const string DeliveredTicketId = "ticket-sample-1";

    /// <summary>A ticket Expo accepted and later reported as a device that will never receive.</summary>
    public const string GoneTicketId = "ticket-sample-2";

    private static readonly HashSet<string> forbiddenPayloadNames = new(
        ["thread", "threadId", "user", "userId", "person", "server", "message", "conversation", "bot", "botName"],
        StringComparer.OrdinalIgnoreCase);

    #endregion

    #region Properties

    /// <summary>
    /// Header names a channel may send. None of them can carry a publisher token or a word of the conversation.
    /// </summary>
    protected virtual IReadOnlySet<string> AllowedHeaders { get; } =
        new HashSet<string>(["Accept", "Content-Type", "Content-Length"], StringComparer.OrdinalIgnoreCase);

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Delivery

    [Fact]
    public void The_channel_has_a_kind()
    {
        Rig(ExpoPushSendAnswer.Accepted).Channel.Kind.Should().NotBeNullOrWhiteSpace();
    }

    [Fact]
    public async Task An_accepted_wake_is_delivered_with_a_ticket()
    {
        var rig = Rig(ExpoPushSendAnswer.Accepted);

        var result = await rig.Channel.Send(rig.Token, Token);

        result.Outcome.Should().Be(PushOutcome.Delivered);
        ExpoPushTokens.IsTicketId(result.TicketId).Should().BeTrue();
        rig.Received().Should().ContainSingle();
    }

    [Fact]
    public async Task The_payload_is_a_generic_wake_and_nothing_about_the_person_thread_or_server()
    {
        var rig = Rig(ExpoPushSendAnswer.Accepted);

        await rig.Channel.Send(rig.Token, Token);

        var received = rig.Received().Should().ContainSingle().Subject;
        received.Address.Should().Be(SendAddress);
        using var payload = JsonDocument.Parse(received.Payload);
        payload.RootElement.GetProperty("to").GetString().Should().Be(rig.Token);
        payload.RootElement.GetProperty("title").GetString().Should().NotBeNullOrWhiteSpace()
            .And.NotContain(rig.Token);
        payload.RootElement.GetProperty("body").GetString().Should().NotBeNullOrWhiteSpace()
            .And.NotContain(rig.Token);
        payload.RootElement.GetProperty("data").EnumerateObject().Select(property => property.Name)
            .Should().Equal("kind");
        payload.RootElement.GetProperty("data").GetProperty("kind").GetString().Should().Be("wake");
        Names(payload.RootElement).Should().NotContain(name => forbiddenPayloadNames.Contains(name));
        Names(payload.RootElement.GetProperty("data")).Should()
            .NotContain(name => forbiddenPayloadNames.Contains(name));
    }

    [Fact]
    public async Task No_header_carries_a_publisher_token_or_anything_about_the_conversation()
    {
        var rig = Rig(ExpoPushSendAnswer.Accepted);

        await rig.Channel.Send(rig.Token, Token);

        var received = rig.Received().Should().ContainSingle().Subject;
        received.Headers.Keys.Should().OnlyContain(name => AllowedHeaders.Contains(name));
        received.Headers.Keys.Should()
            .NotContain(name => name.Equals("Authorization", StringComparison.OrdinalIgnoreCase));
        received.Headers.Values.Should().NotContain(value => value.Contains(rig.Token, StringComparison.Ordinal));
    }

    #endregion

    #region Failures

    [Fact]
    public async Task A_token_the_service_will_never_deliver_to_is_gone()
    {
        var rig = Rig(ExpoPushSendAnswer.Gone);

        (await rig.Channel.Send(rig.Token, Token))
            .Should().Be(new ExpoPushSendResult(PushOutcome.SubscriptionGone, null));
    }

    [Theory]
    [InlineData("")]
    [InlineData("not-a-token")]
    [InlineData("ExponentPushToken[]")]
    [InlineData("ExponentPushToken[abc!]")]
    public async Task A_malformed_token_is_gone_and_nothing_is_sent(string token)
    {
        var rig = Rig(ExpoPushSendAnswer.Accepted);

        (await rig.Channel.Send(token, Token)).Outcome.Should().Be(PushOutcome.SubscriptionGone);
        rig.Received().Should().BeEmpty();
    }

    [Theory]
    [InlineData(ExpoPushSendAnswer.TooManyRequests)]
    [InlineData(ExpoPushSendAnswer.Unavailable)]
    [InlineData(ExpoPushSendAnswer.Refused)]
    [InlineData(ExpoPushSendAnswer.Malformed)]
    [InlineData(ExpoPushSendAnswer.Unreachable)]
    [InlineData(ExpoPushSendAnswer.Blocked)]
    public async Task A_service_that_is_busy_down_or_unreachable_is_tried_again_later(ExpoPushSendAnswer answer)
    {
        var rig = Rig(answer);

        (await rig.Channel.Send(rig.Token, Token))
            .Should().Be(new ExpoPushSendResult(PushOutcome.RetryLater, null));
    }

    [Fact]
    public async Task Cancellation_throws_and_is_not_an_outcome()
    {
        var rig = Rig(ExpoPushSendAnswer.Accepted);
        using var cancelled = new CancellationTokenSource();
        await cancelled.CancelAsync();

        var send = () => rig.Channel.Send(rig.Token, cancelled.Token);

        await send.Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion

    #region Receipts

    [Fact]
    public async Task A_delivered_receipt_is_delivered()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Delivered);

        var receipts = await rig.Channel.ReadReceipts(rig.TicketIds, Token);

        receipts.Should().Equal(new ExpoPushReceipt(DeliveredTicketId, PushOutcome.Delivered));
        var received = rig.Received().Should().ContainSingle().Subject;
        received.Address.Should().Be(ReceiptAddress);
        using var payload = JsonDocument.Parse(received.Payload);
        payload.RootElement.EnumerateObject().Select(property => property.Name).Should().Equal("ids");
        payload.RootElement.GetProperty("ids").EnumerateArray().Select(id => id.GetString())
            .Should().Equal(rig.TicketIds);
        received.Payload.Should().NotContain("ExponentPushToken");
        received.Payload.Should().NotContain("ExpoPushToken");
        received.Headers.Keys.Should()
            .NotContain(name => name.Equals("Authorization", StringComparison.OrdinalIgnoreCase));
    }

    [Fact]
    public async Task A_receipt_that_the_device_is_gone_is_subscription_gone()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Gone);

        (await rig.Channel.ReadReceipts(rig.TicketIds, Token))
            .Should().Equal(new ExpoPushReceipt(GoneTicketId, PushOutcome.SubscriptionGone));
    }

    [Fact]
    public async Task Mixed_receipts_keep_each_ticket_outcome()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Mixed);

        (await rig.Channel.ReadReceipts(rig.TicketIds, Token)).Should().Equal(
            new ExpoPushReceipt(DeliveredTicketId, PushOutcome.Delivered),
            new ExpoPushReceipt(GoneTicketId, PushOutcome.SubscriptionGone));
    }

    [Fact]
    public async Task A_missing_receipt_is_left_pending()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Pending);

        (await rig.Channel.ReadReceipts(rig.TicketIds, Token)).Should().BeEmpty();
        rig.Received().Should().ContainSingle();
    }

    [Theory]
    [InlineData(ExpoPushReceiptAnswer.Unavailable)]
    [InlineData(ExpoPushReceiptAnswer.Malformed)]
    [InlineData(ExpoPushReceiptAnswer.Unreachable)]
    [InlineData(ExpoPushReceiptAnswer.Blocked)]
    public async Task Receipts_that_cannot_be_read_are_left_pending(ExpoPushReceiptAnswer answer)
    {
        var rig = ReceiptRig(answer);

        (await rig.Channel.ReadReceipts(rig.TicketIds, Token)).Should().BeEmpty();
    }

    [Fact]
    public async Task Receipts_are_not_asked_for_when_no_ticket_id_is_well_formed()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Delivered);

        (await rig.Channel.ReadReceipts(["", "not a ticket", "ticket/1"], Token)).Should().BeEmpty();
        rig.Received().Should().BeEmpty();
    }

    [Fact]
    public async Task Receipt_cancellation_throws_and_is_not_an_outcome()
    {
        var rig = ReceiptRig(ExpoPushReceiptAnswer.Delivered);
        using var cancelled = new CancellationTokenSource();
        await cancelled.CancelAsync();

        var read = () => rig.Channel.ReadReceipts(rig.TicketIds, cancelled.Token);

        await read.Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion

    #region Rig

    /// <summary>A channel whose send address answers with <paramref name="answer"/>, offline.</summary>
    protected abstract ExpoPushRig Rig(ExpoPushSendAnswer answer);

    /// <summary>A channel whose receipt address answers with <paramref name="answer"/>, offline.</summary>
    protected abstract ExpoPushReceiptRig ReceiptRig(ExpoPushReceiptAnswer answer);

    #endregion

    #region Private Methods

    private static IEnumerable<string> Names(JsonElement element) =>
        element.ValueKind == JsonValueKind.Object
            ? element.EnumerateObject().Select(property => property.Name)
            : [];

    #endregion
}
