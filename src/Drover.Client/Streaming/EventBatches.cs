namespace Drover.Client.Streaming;

/// <summary>
/// Groups a stream's items that arrive close together. A screen that picks a run up again after the app was away
/// is handed every event it missed at once; showing each one as its own change replays the run a step at a time
/// instead of landing where it is now. One batch is everything that arrived within <c>settle</c> of the first item,
/// so nothing is dropped and the order is kept; only how often the screen is told changes.
/// </summary>
public static class EventBatches
{
    #region Public Methods

    public static async IAsyncEnumerable<IReadOnlyList<T>> Batched<T>(
        this IAsyncEnumerable<T> source,
        TimeSpan settle,
        [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        var channel = Channel.CreateUnbounded<T>(new() { SingleReader = true, SingleWriter = true });
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var pump = Pump(source, channel.Writer, stop.Token);

        try
        {
            while (await channel.Reader.WaitToReadAsync(cancellationToken))
            {
                await Task.Delay(settle, cancellationToken);
                List<T> batch = [];
                while (channel.Reader.TryRead(out var item))
                {
                    batch.Add(item);
                }

                if (batch.Count > 0)
                {
                    yield return batch;
                }
            }
        }
        finally
        {
            await stop.CancelAsync();
            await pump;
        }
    }

    #endregion

    #region Private Methods

    // Whatever ends the source, even a failure, is handed to the reader after the items that came before it.
    private static async Task Pump<T>(IAsyncEnumerable<T> source, ChannelWriter<T> writer, CancellationToken cancellationToken) =>
        writer.TryComplete(await Copy(source, writer, cancellationToken));

    private static async Task<Exception?> Copy<T>(IAsyncEnumerable<T> source, ChannelWriter<T> writer, CancellationToken cancellationToken)
    {
        try
        {
            await foreach (var item in source.WithCancellation(cancellationToken))
            {
                await writer.WriteAsync(item, cancellationToken);
            }

            return null;
        }
        catch (Exception exception)
        {
            return exception;
        }
    }

    #endregion
}
