namespace Drover.Server.Voice;

/// <summary>
/// Moves one authorized cellular call's PCM audio between its device socket and live voice session. The caller owns
/// both endpoints and their authorization. This bridge reports finalized transcript turns to its caller, paces audio
/// to the handset and retains at most 30 seconds of provider output while preserving immediate barge-in.
/// </summary>
public static class CellularMedia
{
    #region Private Fields

    private static readonly TimeSpan inputStall = TimeSpan.FromSeconds(30);

    private static readonly TimeSpan operationStall = TimeSpan.FromSeconds(10);

    private static readonly byte[] flushOutput = [FlushOutput];

    private static readonly TimeSpan frameDuration = TimeSpan.FromMilliseconds(FrameMilliseconds);

    #endregion

    #region Constants

    public const int FrameMilliseconds = 20;

    public const int FrameBytes = RealtimeAudio.SampleRate
        * RealtimeAudio.BytesPerSample
        * RealtimeAudio.Channels
        * FrameMilliseconds
        / 1000;

    private const byte FlushOutput = 1;

    private const byte RequestDisconnect = 6;

    private const int MaxBufferedFrames = 30_000 / FrameMilliseconds;

    private const int MaxCatchupFrames = 2;

    #endregion

    #region Public Methods

    /// <summary>
    /// Runs until either endpoint closes, fails or is cancelled. Each socket binary message is exactly one PCM frame.
    /// A one-byte server message with value one tells the device to discard audio queued for playback after barge-in.
    /// A six requests a disconnect after the final audio. The phone confirms with a normal close.
    /// </summary>
    public static Task Run(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        CancellationToken cancellationToken,
        Action<PhoneCallTurn>? onTurn = null,
        Action? onFirstAudio = null,
        Func<string?>? takeGuidance = null,
        bool allowDisconnect = false) =>
        Run(socket, voice, inputStall, operationStall, TimeProvider.System, cancellationToken, onTurn, onFirstAudio, takeGuidance, allowDisconnect);

    #endregion

    #region Transfer

    internal static async Task Run(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan receiveStall,
        TimeSpan sendStall,
        CancellationToken cancellationToken,
        Action<PhoneCallTurn>? onTurn = null) =>
        await Run(
            socket,
            voice,
            receiveStall,
            sendStall,
            TimeProvider.System,
            cancellationToken,
            onTurn);

    internal static async Task Run(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan receiveStall,
        TimeSpan sendStall,
        TimeProvider time,
        CancellationToken cancellationToken,
        Action<PhoneCallTurn>? onTurn = null,
        Action? onFirstAudio = null,
        Func<string?>? takeGuidance = null,
        bool allowDisconnect = false)
    {
        ArgumentNullException.ThrowIfNull(socket);
        ArgumentNullException.ThrowIfNull(voice);

        using var running = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var upstream = Upstream(socket, voice, receiveStall, sendStall, takeGuidance, running.Token);
        var downstream = Downstream(socket, voice, sendStall, time, onTurn, onFirstAudio, allowDisconnect, running.Token);
        var first = await Task.WhenAny(upstream, downstream);

        try
        {
            await first;
            if (ReferenceEquals(first, downstream) && await downstream)
            {
                // Only the handset can confirm that Telecom actually disconnected.
                await upstream.WaitAsync(TimeSpan.FromSeconds(5), cancellationToken);
            }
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
        Func<string?>? takeGuidance,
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
                    if (socket.CloseStatus is { } status && status != WebSocketCloseStatus.NormalClosure)
                    {
                        throw new IOException("The handset ended the call abnormally.");
                    }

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

            if (takeGuidance?.Invoke() is { } advice)
            {
                await WithDeadline(
                    token => voice.SendGuidance(advice, token).AsTask(),
                    sendStall,
                    "The live voice provider stopped accepting guidance.",
                    cancellationToken);
            }

            await WithDeadline(
                token => voice.SendAudio(frame, token).AsTask(),
                sendStall,
                "The live voice provider stopped accepting cellular audio.",
                cancellationToken);
        }
    }

    private static async Task<bool> Downstream(
        WebSocket socket,
        IRealtimeVoiceSession voice,
        TimeSpan sendStall,
        TimeProvider time,
        Action<PhoneCallTurn>? onTurn,
        Action? onFirstAudio,
        bool allowDisconnect,
        CancellationToken cancellationToken)
    {
        var frame = new byte[FrameBytes];
        var filled = 0;
        using var playback = new Playback(socket, sendStall, time, onFirstAudio, cancellationToken);

        try
        {
            await foreach (var happened in voice.Read(playback.Token))
            {
                switch (happened)
                {
                    case RealtimeAudioOut audio:
                        filled = QueueAudio(playback, audio.Samples, frame, filled);
                        break;
                    case RealtimePersonStartedSpeaking:
                        filled = 0;
                        playback.Interrupt();
                        break;
                    case RealtimePersonSaid { Text: { } text } when !string.IsNullOrWhiteSpace(text):
                        onTurn?.Invoke(new PhoneCallTurn("user", text.Trim()));
                        break;
                    case RealtimeBotSaid { Text: { } text } when !string.IsNullOrWhiteSpace(text):
                        filled = QueuePartial(playback, frame, filled);
                        onTurn?.Invoke(new PhoneCallTurn("assistant", text.Trim()));
                        break;
                    case RealtimeFailed failed:
                        throw new ModelProviderException(failed.Failure, failed.Message);
                    case RealtimeToolRequested { Name: VoiceService.EndCellularCall } end
                        when allowDisconnect && EmptyArguments(end.Arguments):
                        _ = QueuePartial(playback, frame, filled);
                        await playback.Complete();
                        await Send(socket, new byte[] { RequestDisconnect }, sendStall, cancellationToken);
                        return true;
                    case RealtimeToolRequested or RealtimeWorkHandedOver:
                        throw ModelProviderException.FromRefusal(
                            "The live voice model requested work that a cellular audio session does not permit.");
                }
            }

            _ = QueuePartial(playback, frame, filled);
            await playback.Complete();
            return false;
        }
        catch (Exception problem)
        {
            var playbackProblem = await playback.Stop();
            if (problem is OperationCanceledException && !cancellationToken.IsCancellationRequested
                && playbackProblem is not null)
            {
                System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(playbackProblem).Throw();
            }

            throw;
        }
    }

    private static bool EmptyArguments(string arguments)
    {
        var value = arguments.AsSpan().Trim();
        return arguments.Length <= 64 && value.Length >= 2 && value[0] == '{' && value[^1] == '}'
            && value[1..^1].Trim().IsEmpty;
    }

    private static int QueueAudio(
        Playback playback,
        ReadOnlyMemory<byte> samples,
        byte[] frame,
        int filled)
    {
        while (!samples.IsEmpty)
        {
            var copied = Math.Min(frame.Length - filled, samples.Length);
            samples[..copied].CopyTo(frame.AsMemory(filled));
            filled += copied;
            samples = samples[copied..];

            if (filled == frame.Length)
            {
                playback.Queue(frame);
                filled = 0;
            }
        }

        return filled;
    }

    private static int QueuePartial(Playback playback, byte[] frame, int filled)
    {
        if (filled == 0)
        {
            return 0;
        }

        Array.Clear(frame, filled, frame.Length - filled);
        playback.Queue(frame);
        return 0;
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

    #region Playback

    private sealed class Playback : IDisposable
    {
        #region Private Fields

        private readonly Lock gate = new();
        private readonly Queue<PlaybackFrame> frames = [];
        private readonly CancellationTokenSource ending;
        private readonly WebSocket socket;
        private readonly TimeSpan sendStall;
        private readonly TimeProvider time;
        private readonly Action? onFirstAudio;
        private readonly Task worker;
        private TaskCompletionSource available = Signal();
        private TaskCompletionSource interrupted = Signal();
        private bool completed;
        private bool pendingFlush;
        private bool sentAudio;
        private Exception? failure;
        private int generation;

        #endregion

        #region Constructors

        public Playback(
            WebSocket socket,
            TimeSpan sendStall,
            TimeProvider time,
            Action? onFirstAudio,
            CancellationToken cancellationToken)
        {
            this.socket = socket;
            this.sendStall = sendStall;
            this.time = time;
            this.onFirstAudio = onFirstAudio;
            ending = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            worker = RunFrames(ending.Token);
        }

        #endregion

        #region Properties

        public CancellationToken Token => ending.Token;

        #endregion

        #region Public Methods

        public void Queue(byte[] frame)
        {
            lock (gate)
            {
                if (completed)
                {
                    return;
                }

                if (frames.Count >= MaxBufferedFrames)
                {
                    throw new InvalidDataException(
                        "The live voice provider produced more than 30 seconds of audio ahead of playback.");
                }

                frames.Enqueue(new([.. frame], generation));
                Wake(ref available);
            }
        }

        public void Interrupt()
        {
            lock (gate)
            {
                generation++;
                frames.Clear();
                pendingFlush = true;
                Wake(ref interrupted);
                Wake(ref available);
            }
        }

        public async Task Complete()
        {
            lock (gate)
            {
                completed = true;
                Wake(ref available);
            }

            await worker;
        }

        public async Task<Exception?> Stop()
        {
            await ending.CancelAsync();
            lock (gate)
            {
                completed = true;
                Wake(ref interrupted);
                Wake(ref available);
            }

            _ = await Settle(worker, Task.CompletedTask);
            return failure;
        }

        #endregion

        #region Interface Implementations

        public void Dispose() => ending.Dispose();

        #endregion

        #region Private Methods

        private async Task SendFrames(CancellationToken cancellationToken)
        {
            var nextFrame = time.GetUtcNow();

            while (await Take(cancellationToken) is { } next)
            {
                if (next.Flush)
                {
                    await Send(socket, flushOutput, sendStall, cancellationToken);
                    nextFrame = time.GetUtcNow();
                    continue;
                }

                if (next.Frame is not { } frame || next.Generation != Volatile.Read(ref generation))
                {
                    continue;
                }

                var remaining = nextFrame - time.GetUtcNow();
                if (remaining > TimeSpan.Zero)
                {
                    var changed = Interrupted();
                    var delay = Task.Delay(remaining, time, cancellationToken);
                    if (await Task.WhenAny(delay, changed) != delay)
                    {
                        continue;
                    }

                    await delay;
                }

                if (next.Generation != Volatile.Read(ref generation))
                {
                    continue;
                }

                await Send(socket, frame, sendStall, cancellationToken);
                if (!sentAudio)
                {
                    sentAudio = true;
                    onFirstAudio?.Invoke();
                }

                var nextTarget = nextFrame + frameDuration;
                var catchupFloor = time.GetUtcNow() - (frameDuration * MaxCatchupFrames);
                nextFrame = nextTarget > catchupFloor ? nextTarget : catchupFloor;
            }
        }

        private async Task RunFrames(CancellationToken cancellationToken)
        {
            try
            {
                await SendFrames(cancellationToken);
            }
            catch (Exception problem) when (!cancellationToken.IsCancellationRequested)
            {
                failure = problem;
                await ending.CancelAsync();
                throw;
            }
        }

        private async Task<PlaybackItem?> Take(CancellationToken cancellationToken)
        {
            while (true)
            {
                Task waiting;
                lock (gate)
                {
                    if (pendingFlush)
                    {
                        pendingFlush = false;
                        return new(null, generation, Flush: true);
                    }

                    if (frames.TryDequeue(out var frame))
                    {
                        return new(frame.Bytes, frame.Generation, Flush: false);
                    }

                    if (completed)
                    {
                        return null;
                    }

                    waiting = available.Task;
                }

                await waiting.WaitAsync(cancellationToken);
            }
        }

        private Task Interrupted()
        {
            lock (gate)
            {
                return interrupted.Task;
            }
        }

        private static TaskCompletionSource Signal() =>
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        private static void Wake(ref TaskCompletionSource signal)
        {
            var waiting = signal;
            signal = Signal();
            waiting.TrySetResult();
        }

        #endregion
    }


    private sealed record PlaybackFrame(byte[] Bytes, int Generation);


    private sealed record PlaybackItem(byte[]? Frame, int Generation, bool Flush);

    #endregion
}
