namespace Drover.Adapters.ExpoPush;

/// <summary>
/// <see cref="IExpoPushChannel"/> over Expo's push HTTP API. The send and receipt addresses are fixed. Delivery is
/// token-only: no publisher access token is sent. The visible alert is generic, and the data is only
/// <c>{ "kind": "wake" }</c>. Logs name a ticket or an outcome, never a token.
/// </summary>
public sealed class ExpoPushChannel(HttpClient http, ILogger<ExpoPushChannel> logger) : IExpoPushChannel
{
    #region Constants

    public static readonly Uri SendAddress = new("https://exp.host/--/api/v2/push/send");

    public static readonly Uri ReceiptAddress = new("https://exp.host/--/api/v2/push/getReceipts");

    public const string AlertTitle = "DroverHand";

    public const string AlertBody = "Something changed. Open DroverHand to see it.";

    private const int MaxAnswerBytes = 64 * 1024;

    #endregion

    #region Properties

    public string Kind => "expo";

    #endregion

    #region Interface Implementations

    public async Task<ExpoPushSendResult> Send(string token, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (!ExpoPushTokens.IsWellFormed(token))
        {
            return new ExpoPushSendResult(PushOutcome.SubscriptionGone, null);
        }

        using var request = new HttpRequestMessage(HttpMethod.Post, SendAddress)
        {
            Content = JsonContent(SendBody(token)),
        };
        request.Headers.TryAddWithoutValidation("Accept", "application/json");

        try
        {
            using var response = await http.SendAsync(request, cancellationToken);
            return await ReadSend(response, cancellationToken);
        }
        catch (HttpRequestException blocked) when (IsBlocked(blocked))
        {
            logger.LogWarning("Expo refused the fixed push address");
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }
        catch (HttpRequestException)
        {
            logger.LogWarning("Expo could not be reached for a wake-up");
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }
        catch (TaskCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("Expo did not answer a wake-up in time");
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }
    }

    public async Task<IReadOnlyList<ExpoPushReceipt>> ReadReceipts(
        IReadOnlyList<string> ticketIds,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var ids = ticketIds.Where(ExpoPushTokens.IsTicketId).Distinct(StringComparer.Ordinal).Take(100).ToArray();
        if (ids.Length == 0)
        {
            return [];
        }

        using var request = new HttpRequestMessage(HttpMethod.Post, ReceiptAddress)
        {
            Content = JsonContent(JsonSerializer.Serialize(new { ids })),
        };
        request.Headers.TryAddWithoutValidation("Accept", "application/json");

        try
        {
            using var response = await http.SendAsync(request, cancellationToken);
            return await ReadReceipts(response, ids, cancellationToken);
        }
        catch (HttpRequestException)
        {
            logger.LogWarning("Expo receipts could not be read");
            return [];
        }
        catch (TaskCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("Expo did not answer a receipt request in time");
            return [];
        }
    }

    #endregion

    #region Private Methods

    private static string SendBody(string token) =>
        JsonSerializer.Serialize(new
        {
            to = token,
            title = AlertTitle,
            body = AlertBody,
            sound = "default",
            priority = "high",
            data = new { kind = "wake" },
        });

    private static StringContent JsonContent(string json) => new(json, Encoding.UTF8, "application/json");

    private async Task<ExpoPushSendResult> ReadSend(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.StatusCode is HttpStatusCode.TooManyRequests or >= HttpStatusCode.InternalServerError)
        {
            logger.LogWarning("Expo answered {Status} to a wake-up; it will be tried again", (int)response.StatusCode);
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }

        if (!response.IsSuccessStatusCode)
        {
            logger.LogWarning("Expo refused a wake-up with {Status}", (int)response.StatusCode);
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }

        var json = await ReadJson(response, cancellationToken);
        if (json is null)
        {
            return new ExpoPushSendResult(PushOutcome.RetryLater, null);
        }

        using (json)
        {
            if (!TryTicket(json.RootElement, out var ticket))
            {
                logger.LogWarning("Expo answered a wake-up in a form this server does not read");
                return new ExpoPushSendResult(PushOutcome.RetryLater, null);
            }

            return OutcomeFromTicket(ticket);
        }
    }

    private async Task<IReadOnlyList<ExpoPushReceipt>> ReadReceipts(
        HttpResponseMessage response,
        IReadOnlyList<string> asked,
        CancellationToken cancellationToken)
    {
        if (!response.IsSuccessStatusCode)
        {
            logger.LogWarning("Expo answered {Status} to a receipt request", (int)response.StatusCode);
            return [];
        }

        var json = await ReadJson(response, cancellationToken);
        if (json is null)
        {
            return [];
        }

        using (json)
        {
            if (!json.RootElement.TryGetProperty("data", out var data) || data.ValueKind != JsonValueKind.Object)
            {
                return [];
            }

            List<ExpoPushReceipt> receipts = [];
            foreach (var ticketId in asked)
            {
                if (!data.TryGetProperty(ticketId, out var receipt))
                {
                    continue;
                }

                receipts.Add(new ExpoPushReceipt(ticketId, OutcomeFromReceipt(receipt)));
            }

            return receipts;
        }
    }

    private ExpoPushSendResult OutcomeFromTicket(JsonElement ticket)
    {
        var status = ticket.TryGetProperty("status", out var statusValue) ? statusValue.GetString() : null;
        if (status is "ok")
        {
            var id = ticket.TryGetProperty("id", out var idValue) ? idValue.GetString() : null;
            return ExpoPushTokens.IsTicketId(id)
                ? new ExpoPushSendResult(PushOutcome.Delivered, id)
                : new ExpoPushSendResult(PushOutcome.Delivered, null);
        }

        var error = ErrorCode(ticket);
        if (IsGone(error))
        {
            logger.LogInformation("Expo reported a device as gone");
            return new ExpoPushSendResult(PushOutcome.SubscriptionGone, null);
        }

        logger.LogWarning("Expo returned ticket status {Status}", status ?? "missing");
        return new ExpoPushSendResult(PushOutcome.RetryLater, null);
    }

    private PushOutcome OutcomeFromReceipt(JsonElement receipt)
    {
        var status = receipt.TryGetProperty("status", out var statusValue) ? statusValue.GetString() : null;
        if (status is "ok")
        {
            return PushOutcome.Delivered;
        }

        var error = ErrorCode(receipt);
        if (IsGone(error))
        {
            logger.LogInformation("Expo receipt reported a device as gone");
            return PushOutcome.SubscriptionGone;
        }

        logger.LogWarning("Expo receipt status {Status}", status ?? "missing");
        return PushOutcome.RetryLater;
    }

    private static bool TryTicket(JsonElement root, out JsonElement ticket)
    {
        ticket = default;
        if (!root.TryGetProperty("data", out var data))
        {
            return false;
        }

        if (data.ValueKind == JsonValueKind.Object)
        {
            ticket = data;
            return true;
        }

        if (data.ValueKind == JsonValueKind.Array && data.GetArrayLength() == 1)
        {
            ticket = data[0];
            return true;
        }

        return false;
    }

    private static string? ErrorCode(JsonElement element) =>
        element.TryGetProperty("details", out var details)
        && details.ValueKind == JsonValueKind.Object
        && details.TryGetProperty("error", out var error)
            ? error.GetString()
            : null;

    private static bool IsGone(string? error) =>
        error is "DeviceNotRegistered";

    private async Task<JsonDocument?> ReadJson(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken);
        using var buffer = new MemoryStream();
        var chunk = new byte[4096];
        int read;
        while ((read = await stream.ReadAsync(chunk, cancellationToken)) > 0)
        {
            if (buffer.Length + read > MaxAnswerBytes)
            {
                logger.LogWarning("Expo answered with more than this server reads");
                return null;
            }

            await buffer.WriteAsync(chunk.AsMemory(0, read), cancellationToken);
        }

        try
        {
            return JsonDocument.Parse(buffer.ToArray());
        }
        catch (JsonException)
        {
            logger.LogWarning("Expo answered with text this server does not read as JSON");
            return null;
        }
    }

    private static bool IsBlocked(HttpRequestException exception) =>
        exception is OutboundBlockedException || exception.InnerException is OutboundBlockedException;

    #endregion
}
