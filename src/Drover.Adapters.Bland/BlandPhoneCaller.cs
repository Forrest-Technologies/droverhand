namespace Drover.Adapters.Bland;

/// <summary>
/// Bland's calls API, one call at a time. Every failure is a <see cref="PhoneCallerException"/> whose message a
/// person can act on and that never carries the key. Cancelling the request cancels the call to Bland, not the phone
/// call Bland already placed.
/// </summary>
public sealed class BlandPhoneCaller(HttpClient http, string apiKey) : IPhoneCaller
{
    #region Private Fields

    private static readonly Uri baseAddress = new("https://api.bland.ai/v1/");

    #endregion

    #region Properties

    public string Kind => "bland";

    #endregion

    #region Interface Implementations

    public async Task<PlacedPhoneCall> PlaceCall(PlacePhoneCallRequest request, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        PhoneNumberRules.EnsureCallable(request.PhoneNumber);

        var body = new Dictionary<string, object?>
        {
            ["phone_number"] = request.PhoneNumber,
            ["task"] = request.Task,
        };

        if (request.Voice is { Length: > 0 } voice)
        {
            body["voice"] = voice;
        }

        if (request.MaxDurationMinutes is { } minutes)
        {
            body["max_duration"] = minutes;
        }

        if (request.FirstSentence is { Length: > 0 } first)
        {
            body["first_sentence"] = first;
        }

        using var message = new HttpRequestMessage(HttpMethod.Post, new Uri(baseAddress, "calls"));
        BlandWire.Authorize(message, apiKey);
        message.Content = new StringContent(JsonSerializer.Serialize(body), Encoding.UTF8, "application/json");

        using var response = await Exchange(message, cancellationToken);
        await EnsureAnswered(response, cancellationToken);
        var answer = await ReadJson(response, cancellationToken);

        if (Text(answer, "status") is "error")
        {
            throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland refused to place the call.");
        }

        if (answer.TryGetProperty("call_id", out var callId) && CallIdOf(callId) is { Length: > 0 } id)
        {
            return new(id, PhoneCallStatus.Queued);
        }

        throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland's answer did not name the call it placed.");
    }

    public async Task<PhoneCallDetails> GetCall(string callId, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (string.IsNullOrWhiteSpace(callId))
        {
            throw new PhoneCallerException(PhoneCallerFailure.NotFound, "No call with that id exists.");
        }

        using var message = new HttpRequestMessage(HttpMethod.Get, new Uri(baseAddress, $"calls/{Uri.EscapeDataString(callId)}"));
        BlandWire.Authorize(message, apiKey);

        using var response = await Exchange(message, cancellationToken);
        await EnsureAnswered(response, cancellationToken);
        var answer = await ReadJson(response, cancellationToken);

        var id = (answer.TryGetProperty("call_id", out var given) ? CallIdOf(given) : null)
            ?? throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland's answer did not name the call.");

        return new(
            id,
            MapStatus(Text(answer, "status") ?? Text(answer, "queue_status")),
            answer.TryGetProperty("completed", out var completed) && completed.ValueKind is JsonValueKind.True,
            DurationSeconds(answer),
            Text(answer, "answered_by"),
            Text(answer, "summary"),
            Transcript(answer));
    }

    #endregion

    #region Private Methods

    private async Task<HttpResponseMessage> Exchange(HttpRequestMessage message, CancellationToken cancellationToken)
    {
        try
        {
            return await http.SendAsync(message, HttpCompletionOption.ResponseHeadersRead, cancellationToken);
        }
        catch (HttpRequestException failure) when (failure is OutboundBlockedException || failure.InnerException is OutboundBlockedException)
        {
            var blocked = failure as OutboundBlockedException ?? (OutboundBlockedException)failure.InnerException!;
            throw new PhoneCallerException(PhoneCallerFailure.NetworkError, blocked.Message, failure);
        }
        catch (HttpRequestException failure)
        {
            throw new PhoneCallerException(PhoneCallerFailure.NetworkError, "Bland could not be reached. Check the server's network, then try again.", failure);
        }
    }

    private static async Task EnsureAnswered(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.IsSuccessStatusCode)
        {
            return;
        }

        _ = await ReadBounded(response, cancellationToken);
        throw (int)response.StatusCode switch
        {
            401 or 403 => new PhoneCallerException(PhoneCallerFailure.InvalidKey, "Bland refused the key. Check it in your Bland account, then paste it again."),
            404 => new PhoneCallerException(PhoneCallerFailure.NotFound, "No call with that id exists."),
            429 => new PhoneCallerException(PhoneCallerFailure.RateLimited, "Bland is limiting requests. Try again in a minute."),
            _ => new PhoneCallerException(PhoneCallerFailure.ProviderError, $"Bland answered with status {(int)response.StatusCode}."),
        };
    }

    private static async Task<JsonElement> ReadJson(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        var body = await ReadBounded(response, cancellationToken);

        try
        {
            using var document = JsonDocument.Parse(body);
            return document.RootElement.Clone();
        }
        catch (JsonException failure)
        {
            throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland's answer could not be read.", failure);
        }
    }

    private static async Task<byte[]> ReadBounded(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.Content.Headers.ContentLength > BlandPhoneCallerProvider.MaxAnswerBytes)
        {
            throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland's answer was larger than this server reads.");
        }

        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken);
        using var buffer = new MemoryStream();
        var chunk = new byte[16 * 1024];
        int read;

        while ((read = await stream.ReadAsync(chunk, cancellationToken)) > 0)
        {
            if (buffer.Length + read > BlandPhoneCallerProvider.MaxAnswerBytes)
            {
                throw new PhoneCallerException(PhoneCallerFailure.ProviderError, "Bland's answer was larger than this server reads.");
            }

            await buffer.WriteAsync(chunk.AsMemory(0, read), cancellationToken);
        }

        return buffer.ToArray();
    }

    /// <summary>Bland reports the id both as a number and as a string, so both are read as text.</summary>
    private static string? CallIdOf(JsonElement value) => value.ValueKind switch
    {
        JsonValueKind.String => value.GetString(),
        JsonValueKind.Number => value.GetRawText(),
        _ => null,
    };

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.String ? value.GetString() : null;

    private static int? DurationSeconds(JsonElement answer) =>
        answer.TryGetProperty("call_length", out var length) && length.ValueKind is JsonValueKind.Number && length.TryGetDouble(out var minutes)
            ? (int)Math.Round(minutes * 60, MidpointRounding.AwayFromZero)
            : null;

    private static PhoneCallStatus MapStatus(string? status) => status?.ToLowerInvariant() switch
    {
        "new" or "queued" or "allocated" => PhoneCallStatus.Queued,
        "started" or "in-progress" or "in_progress" or "inprogress" => PhoneCallStatus.InProgress,
        "complete" or "completed" => PhoneCallStatus.Completed,
        "no-answer" or "no_answer" or "busy" => PhoneCallStatus.NoAnswer,
        "canceled" or "cancelled" => PhoneCallStatus.Cancelled,
        null => PhoneCallStatus.Unknown,
        var value when value.EndsWith("_error", StringComparison.Ordinal) || value == "failed" || value == "error" => PhoneCallStatus.Failed,
        _ => PhoneCallStatus.Unknown,
    };

    private static List<PhoneCallTurn> Transcript(JsonElement answer)
    {
        if (!answer.TryGetProperty("transcripts", out var transcripts) || transcripts.ValueKind is not JsonValueKind.Array)
        {
            return [];
        }

        List<PhoneCallTurn> turns = [];

        foreach (var entry in transcripts.EnumerateArray())
        {
            if (entry.ValueKind is not JsonValueKind.Object)
            {
                continue;
            }

            var text = Text(entry, "text");

            if (string.IsNullOrWhiteSpace(text))
            {
                continue;
            }

            turns.Add(new(Text(entry, "user") ?? "unknown", text, SpokenAt(entry)));
        }

        return turns;
    }

    private static DateTimeOffset? SpokenAt(JsonElement entry) =>
        entry.TryGetProperty("created_at", out var created)
        && created.ValueKind is JsonValueKind.String
        && DateTimeOffset.TryParse(created.GetString(), CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var spoken)
            ? spoken
            : null;

    #endregion
}
