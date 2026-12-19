namespace Drover.Adapters.Tests;

/// <summary>
/// The Expo channel against recorded Expo answers, offline. No live push leaves the test, and no real token is used.
/// </summary>
public sealed class ExpoPushConformanceTests : ExpoPushChannelConformance
{
    #region Constants

    private const string SampleToken = "ExponentPushToken[sample-device-1]";

    #endregion

    #region Rig

    protected override ExpoPushRig Rig(ExpoPushSendAnswer answer)
    {
        var handler = SendHandler(answer);
        return new ExpoPushRig(Channel(handler), SampleToken, () => Received(handler));
    }

    protected override ExpoPushReceiptRig ReceiptRig(ExpoPushReceiptAnswer answer)
    {
        var handler = ReceiptHandler(answer);
        IReadOnlyList<string> tickets = answer switch
        {
            ExpoPushReceiptAnswer.Gone => [GoneTicketId],
            ExpoPushReceiptAnswer.Mixed => [DeliveredTicketId, GoneTicketId],
            _ => [DeliveredTicketId],
        };
        return new ExpoPushReceiptRig(Channel(handler), tickets, () => Received(handler));
    }

    #endregion

    #region Private Methods

    private static ExpoPushChannel Channel(HttpMessageHandler handler) =>
        new(new FixtureHttpClientFactory(handler).CreateClient("expo"), NullLogger<ExpoPushChannel>.Instance);

    private static HttpMessageHandler SendHandler(ExpoPushSendAnswer answer) => answer switch
    {
        ExpoPushSendAnswer.Unreachable => new ScriptedHandler((_, _, _) =>
            throw new HttpRequestException("No route to Expo.")),

        // As the checked outbound handler fails a connection it refuses: the refusal inside a request failure.
        ExpoPushSendAnswer.Blocked => new ScriptedHandler((_, _, _) => throw new HttpRequestException(
            "The connection was refused.",
            new OutboundBlockedException("This server does not allow requests to private addresses."))),
        _ => new RecordedHandler(RecordedFixture.Load("expo-push", SendFixture(answer))),
    };

    private static HttpMessageHandler ReceiptHandler(ExpoPushReceiptAnswer answer) => answer switch
    {
        ExpoPushReceiptAnswer.Unreachable => new ScriptedHandler((_, _, _) =>
            throw new HttpRequestException("No route to Expo.")),
        ExpoPushReceiptAnswer.Blocked => new ScriptedHandler((_, _, _) => throw new HttpRequestException(
            "The connection was refused.",
            new OutboundBlockedException("This server does not allow requests to private addresses."))),
        _ => new RecordedHandler(RecordedFixture.Load("expo-push", ReceiptFixture(answer))),
    };

    private static string SendFixture(ExpoPushSendAnswer answer) => answer switch
    {
        ExpoPushSendAnswer.Accepted => "accepted",
        ExpoPushSendAnswer.Gone => "gone",
        ExpoPushSendAnswer.TooManyRequests => "too_many_requests",
        ExpoPushSendAnswer.Unavailable => "unavailable",
        ExpoPushSendAnswer.Malformed => "malformed",
        _ => "refused",
    };

    private static string ReceiptFixture(ExpoPushReceiptAnswer answer) => answer switch
    {
        ExpoPushReceiptAnswer.Delivered => "receipt_delivered",
        ExpoPushReceiptAnswer.Gone => "receipt_gone",
        ExpoPushReceiptAnswer.Mixed => "receipt_mixed",
        ExpoPushReceiptAnswer.Pending => "receipt_pending",
        ExpoPushReceiptAnswer.Malformed => "receipt_malformed",
        _ => "receipt_unavailable",
    };

    private static IReadOnlyList<ReceivedExpoPush> Received(HttpMessageHandler handler) =>
        handler is RecordedHandler recorded
            ? [.. recorded.Requests.Select(request => new ReceivedExpoPush(
                request.Uri,
                request.Headers.Concat(request.ContentHeaders)
                    .ToDictionary(header => header.Key, header => header.Value, StringComparer.OrdinalIgnoreCase),
                request.Body))]
            : [];

    #endregion
}
