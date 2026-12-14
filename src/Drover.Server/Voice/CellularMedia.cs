namespace Drover.Server.Voice;

/// <summary>
/// Moves one authorized cellular call's PCM audio between its device socket and live voice session. The caller owns
/// both endpoints and their authorization. This bridge reports finalized transcript turns to its caller and buffers
/// at most one 20 ms frame in each direction.
/// </summary>
public static class CellularMedia
{
    #region Private Fields

    private static readonly TimeSpan inputStall = TimeSpan.FromSeconds(30);

    private static readonly TimeSpan operationStall = TimeSpan.FromSeconds(10);

    private static readonly byte[] flushOutput = [FlushOutput];

    #endregion

    #region Constants

    public const int FrameMilliseconds = 20;

    public const int FrameBytes = RealtimeAudio.SampleRate
        * RealtimeAudio.BytesPerSample
        * RealtimeAudio.Channels
        * FrameMilliseconds
        / 1000;

    private const byte FlushOutput = 1;

    #endregion

    #region Public Methods

    /// <summary>
    /// Runs until either endpoint closes, fails or is cancelled. Each socket binary message is exactly one PCM frame.
    /// A one-byte server message with value one tells the device to discard audio queued for playback after barge-in.
    /// </summary>
    public static Task Run(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        CancellationToken cancellationToken,
        Action<PhoneCallTurn>? onTurn = null) =>
        Run(socket, voice, inputStall, operationStall, cancellationToken, onTurn);

    #endregion

    #region Transfer

    internal static async Task Run(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan receiveStall,
        TimeSpan sendStall,
        CancellationToken cancellationToken,
        Action<PhoneCallTurn>? onTurn = null)
    {
        ArgumentNullException.ThrowIfNull(socket);
        ArgumentNullException.ThrowIfNull(voice);

        using var running = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var upstream = Upstream(socket, voice, receiveStall, sendStall, running.Token);
        var downstream = Downstream(socket, voice, sendStall, onTurn, running.Token);
        var first = await Task.WhenAny(upstream, downstream);

        try
        {
            await first;
        }
        finally
        {
            await running.CancelAsync();
            _ = await Settle(upstream, first);
            _ = await Settle(downstream, first);
        }
    }

    private static async Task Upstream(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan receiveStall,
        TimeSpan sendStall,
        CancellationToken cancellationToken)
    {
        var frame = new byte[FrameBytes];

        while (true)
        {
            var filled = 0;
            ValueWebSocketReceiveResult received;

            do
            {
                if (filled == frame.Length)
                {
                    throw new InvalidDataException("A cellular audio message exceeded one PCM frame.");
                }

                received = await Receive(socket, frame.AsMemory(filled), receiveStall, cancellationToken);
                filled += received.Count;

                if (received.MessageType is WebSocketMessageType.Close)
                {
                    return;
                }

                if (received.MessageType is not WebSocketMessageType.Binary)
                {
                    throw new InvalidDataException("A cellular media socket accepts binary PCM frames only.");
                }
            }
            while (!received.EndOfMessage);

            if (filled != frame.Length)
            {
                throw new InvalidDataException("A cellular audio message was not one complete PCM frame.");
            }

            await WithDeadline(
                token => voice.SendAudio(frame, token).AsTask(),
                sendStall,
                "The live voice provider stopped accepting cellular audio.",
                cancellationToken);
        }
    }

    private static async Task Downstream(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan sendStall,
        Action<PhoneCallTurn>? onTurn,
        CancellationToken cancellationToken)
    {
        var frame = new byte[FrameBytes];
        var filled = 0;

        await foreach (var happened in voice.Read(cancellationToken))
        {
            switch (happened)
            {
                case RealtimeAudioOut audio:
                    filled = await SendAudio(socket, audio.Samples, frame, sendStall, filled, cancellationToken);
                    break;
                case RealtimePersonStartedSpeaking:
                    filled = 0;
                    await Send(socket, flushOutput, sendStall, cancellationToken);
                    break;
                case RealtimePersonSaid { Text: { } text } when !string.IsNullOrWhiteSpace(text):
                    onTurn?.Invoke(new PhoneCallTurn("user", text.Trim()));
                    break;
                case RealtimeBotSaid { Text: { } text } when !string.IsNullOrWhiteSpace(text):
                    onTurn?.Invoke(new PhoneCallTurn("assistant", text.Trim()));
                    break;
                case RealtimeFailed failed:
                    throw new ModelProviderException(failed.Failure, failed.Message);
                case RealtimeToolRequested or RealtimeWorkHandedOver:
                    throw ModelProviderException.FromRefusal(
                        "The live voice model requested work that a cellular audio session does not permit.");
            }
        }

        if (filled != 0)
        {
            throw new InvalidDataException("The live voice provider ended with an incomplete PCM frame.");
        }
    }

    private static async Task<int> SendAudio(
        WebSocket socket,
        ReadOnlyMemory<byte> samples,
        byte[] frame,
        TimeSpan sendStall,
        int filled,
        CancellationToken cancellationToken)
    {
        while (!samples.IsEmpty)
        {
            var copied = Math.Min(frame.Length - filled, samples.Length);
            samples[..copied].CopyTo(frame.AsMemory(filled));
            filled += copied;
            samples = samples[copied..];

            if (filled == frame.Length)
            {
                await Send(socket, frame, sendStall, cancellationToken);
                filled = 0;
            }
        }

        return filled;
    }

    #endregion

    #region Deadlines

    private static async Task<ValueWebSocketReceiveResult> Receive(
        WebSocket socket,
        Memory<byte> buffer,
        TimeSpan stall,
        CancellationToken cancellationToken)
    {
        try
        {
            return await socket.ReceiveAsync(buffer, cancellationToken).AsTask().WaitAsync(stall, cancellationToken);
        }
        catch (TimeoutException problem)
        {
            throw new TimeoutException("The cellular device stopped sending audio.", problem);
        }
    }

    private static Task Send(
        WebSocket socket,
        ReadOnlyMemory<byte> bytes,
        TimeSpan stall,
        CancellationToken cancellationToken) =>
        WithDeadline(
            token => socket.SendAsync(bytes, WebSocketMessageType.Binary, endOfMessage: true, token).AsTask(),
            stall,
            "The cellular device stopped accepting audio.",
            cancellationToken);

    private static async Task WithDeadline(
        Func<CancellationToken, Task> operation,
        TimeSpan stall,
        string message,
        CancellationToken cancellationToken)
    {
        using var stopped = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        stopped.CancelAfter(stall);

        try
        {
            await operation(stopped.Token).WaitAsync(stall, cancellationToken);
        }
        catch (OperationCanceledException problem) when (!cancellationToken.IsCancellationRequested)
        {
            throw new TimeoutException(message, problem);
        }
        catch (TimeoutException problem)
        {
            throw new TimeoutException(message, problem);
        }
    }

    private static async Task<Exception?> Settle(Task side, Task first)
    {
        if (ReferenceEquals(side, first))
        {
            return null;
        }

        try
        {
            await side;
            return null;
        }
        catch (Exception problem)
        {
            // The first completed side owns the result. This returns its cancelled peer's observed exception.
            return problem;
        }
    }

    #endregion
}
