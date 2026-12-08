namespace Drover.Client.Streaming;

/// <summary>
/// Reads one run's events and keeps reading across dropped connections. It remembers the last sequence number it
/// handed out, sends it as <c>Last-Event-ID</c> when it connects again, and drops anything at or below it, so the
/// caller sees every event once, in order. The phone locking, the tab sleeping, and the server restarting all look
/// the same from here. The server closes the stream when the root run has ended and everything is sent, and this
/// reader ends with it. While <see cref="StreamPresence"/> says the app is off screen the reader holds no connection,
/// and it picks up from the same number the moment the app is back.
/// </summary>
public sealed class RunEventReader(
    HttpClient http,
    string runPath,
    Guid rootRunId,
    StreamPresence? presence = null,
    Action<Exception>? dropped = null,
    Action? connected = null,
    TimeProvider? timeProvider = null)
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    #endregion

    #region Public Methods

    public async IAsyncEnumerable<RunEventResponse> Read(long afterSeq, [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        var last = afterSeq;
        var backoff = new Backoff();
        var connection = new SseConnection(http, $"{runPath}/events", presence, dropped, connected, timeProvider);

        while (true)
        {
            var ended = false;

            if (presence is not null)
            {
                await presence.WhenShown(cancellationToken);
            }

            await foreach (var data in connection.Read(last.ToString(CultureInfo.InvariantCulture), cancellationToken))
            {
                if (JsonSerializer.Deserialize<RunEventResponse>(data, json) is not { } stored || stored.Seq <= last)
                {
                    continue;
                }

                last = stored.Seq;
                backoff.Reset();
                yield return stored;
                ended = stored.RunId == rootRunId && RunEventTypes.IsTerminal(stored.Type);
            }

            if (ended)
            {
                yield break;
            }

            // Leaving the screen is not a drop: connect again as soon as the app is back, without waiting out a backoff.
            // The connection says why it ended, because the app may be back on screen by now.
            if (connection.EndedByPause || presence is { IsShown: false })
            {
                backoff.Reset();
                continue;
            }

            if (await HasEndedWithNothingLeft(last, cancellationToken))
            {
                yield break;
            }

            // The server closed the stream before the run ended, as it does when it shuts down. Tell the screen too.
            dropped?.Invoke(new IOException("The event stream ended before the run did."));
            await Task.Delay(backoff.Next(), cancellationToken);
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// A stream that stops without the run's last event is a dropped connection, with one exception: a reader that
    /// had already seen the last event gets an empty stream. Asking the run tells the two apart.
    /// </summary>
    private async Task<bool> HasEndedWithNothingLeft(long last, CancellationToken cancellationToken)
    {
        var asked = await AskRun(cancellationToken);
        return asked.Value is { Status: "completed" or "failed" or "cancelled" } run && run.LastEventSeq <= last;
    }

    private async Task<Attempt<RunSummary>> AskRun(CancellationToken cancellationToken)
    {
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, runPath);
            using var response = await DroverApi.SendWithLimit(
                http, request, HttpCompletionOption.ResponseContentRead, timeProvider, null, cancellationToken);
            return response.IsSuccessStatusCode
                ? new Attempt<RunSummary>(await response.Content.ReadFromJsonAsync<RunSummary>(json, cancellationToken), null)
                : default;
        }
        catch (HttpRequestException unreachable)
        {
            return new Attempt<RunSummary>(null, unreachable);
        }
    }

    #endregion
}
