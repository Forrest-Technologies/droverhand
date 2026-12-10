namespace Drover.Server.Voice.Avatars;

/// <summary>
/// Feeds only the bot's speech into the avatar, independently of the call's voice and transcript. The avatar has to
/// say exactly what the person hears, when they hear it: speech the client drops after an interruption is not sent,
/// and when the bot has been quiet for longer than everything already sent takes to say, anything the avatar still
/// holds is stale and is cleared before the next words, so each answer starts in step with the call's voice.
/// The provider's session can be started with <see cref="Connect"/> before the call is ready to show it, so a call
/// that starts with its face waits for the slower of the face and the voice, not for one after the other.
/// </summary>
internal sealed class CallAvatar(
    Func<Func<ILiveAvatar, CancellationToken, Task>, CancellationToken, Task> open,
    ILogger logger,
    TimeProvider? clock = null)
{
    #region Private Fields

    /// <summary>The call's voice: mono PCM16 at 24 kHz, so 48 bytes a millisecond.</summary>
    private const double CallBytesPerMs = 48.0;

    private const int RtpTicksPerMillisecond = 90;

    private const int MaxPendingAnswers = 64;

    /// <summary>Speech sent to the avatar in one message: about 190 ms at 24 kHz, the size the providers suggest.</summary>
    private const int MostBytesPerMessage = 9000;

    /// <summary>How late an avatar may still be finishing speech before what it holds is treated as stale.</summary>
    private static readonly TimeSpan staleAfter = TimeSpan.FromMilliseconds(750);

    private static readonly TimeSpan firstPictureTimeout = TimeSpan.FromSeconds(15);

    private static readonly TimeSpan pictureStallTimeout = TimeSpan.FromSeconds(4);

    private readonly Channel<ReadOnlyMemory<byte>> sound = Channel.CreateBounded<ReadOnlyMemory<byte>>(
        new BoundedChannelOptions(400) { SingleReader = true, FullMode = BoundedChannelFullMode.Wait });

    private readonly TimeProvider time = clock ?? TimeProvider.System;

    private readonly Lock gate = new();

    private bool streamingAudio;

    // Mirrors the client: after an interruption it drops the rest of the answer until the next exchange.
    private bool dropping;

    // Whether the avatar may still hold speech that a clear has not removed.
    private bool holding;

    // When the person finishes hearing everything sent so far, as a timestamp of the clock.
    private long heardUntil;

    private readonly Queue<SpeechSegment> speechSegments = [];

    private SpeechSegment? latestSpeech;

    private uint? firstSpeechPicture;

    private int lastPictureMs;

    private int pendingClears;

    private bool stalled;

    // Given the call's way to show a picture once the call is running. The provider's session waits for it.
    private readonly TaskCompletionSource<Action<LiveAvatarFrame>> watched =
        new(TaskCreationOptions.RunContinuationsAsynchronously);

    private CancellationTokenSource? connecting;

    // The session at the provider, from its first connection to its end.
    private Task? session;

    #endregion

    #region Properties

    public bool IsStalled => Volatile.Read(ref stalled);

    #endregion

    #region Public Methods

    /// <summary>
    /// Starts the session at the provider now, ahead of <see cref="Run"/>. Its pictures are shown from when the call
    /// runs it. A face connected this way and never run is let go with <see cref="Abandon"/>.
    /// </summary>
    public void Connect(CancellationToken cancellationToken)
    {
        if (session is not null)
        {
            return;
        }

        var started = time.GetTimestamp();
        connecting = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        session = open(async (avatar, stopped) =>
        {
            logger.LogInformation(
                "The live avatar connected in {ElapsedMs} ms", (long)time.GetElapsedTime(started).TotalMilliseconds);

            // Speech is taken from here on, and said in order once the call shows the face.
            Volatile.Write(ref streamingAudio, true);
            try
            {
                // A short silence lets the service show a face before the first answer.
                await avatar.Speak(new byte[3200], stopped);
                await Stream(avatar, await watched.Task.WaitAsync(stopped), stopped);
            }
            finally
            {
                Volatile.Write(ref streamingAudio, false);
            }
        }, connecting.Token);
    }

    /// <summary>Closes a session that was connected ahead of a call that never ran it.</summary>
    public async Task Abandon()
    {
        if (session is not { } opened || connecting is not { } stop)
        {
            return;
        }

        await stop.CancelAsync();
        try
        {
            await opened;
        }
        catch (Exception problem)
        {
            // Provider exceptions can carry credentials and response bodies. Only log the exception type.
            logger.LogDebug("A live avatar connected ahead of its call was let go ({Reason})", problem.GetType().Name);
        }
        finally
        {
            sound.Writer.TryComplete();
            stop.Dispose();
        }
    }

    public void Speak(ReadOnlyMemory<byte> pcm, long answer = 0, long answerByteOffset = 0)
    {
        if (pcm.IsEmpty || !Volatile.Read(ref streamingAudio))
        {
            return;
        }

        lock (gate)
        {
            if (dropping)
            {
                return;
            }

            var now = time.GetTimestamp();
            if (holding && now > heardUntil + Ticks(staleAfter))
            {
                // Everything sent before was due long ago. Whatever the avatar still holds would play late.
                Add(ReadOnlyMemory<byte>.Empty);
            }

            if (answer > 0 && !RememberSpeech(answer, answerByteOffset, pcm.Length))
            {
                sound.Writer.TryComplete();
                return;
            }

            heardUntil = Math.Max(now, heardUntil) + Ticks(TimeSpan.FromMilliseconds(pcm.Length / CallBytesPerMs));
            holding = true;
            Add(pcm);
        }
    }

    /// <summary>The person talked over the bot: the avatar stops, and the rest of this answer is not for it.</summary>
    public void Interrupt()
    {
        if (!Volatile.Read(ref streamingAudio))
        {
            return;
        }

        lock (gate)
        {
            dropping = true;
            Add(ReadOnlyMemory<byte>.Empty);
        }
    }

    /// <summary>A new exchange began, so the bot's speech is heard again, as it is on the client.</summary>
    public bool Resume()
    {
        lock (gate)
        {
            var wasDropping = dropping;
            dropping = false;
            return wasDropping;
        }
    }

    public async Task Run(
        Action<byte[], SpeechPosition?> show,
        Action showStall,
        Action unavailable,
        CancellationToken cancellationToken)
    {
        using var deadline = new CancellationTokenSource(firstPictureTimeout, time);
        using var running = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, deadline.Token);
        var pictures = new Lock();
        long? lastPicture = null;
        using var stallClock = time.CreateTimer(_ =>
        {
            lock (pictures)
            {
                if (lastPicture is { } seen && time.GetElapsedTime(seen) >= pictureStallTimeout
                    && !running.IsCancellationRequested)
                {
                    Volatile.Write(ref stalled, true);
                    showStall();
                }
            }
        }, null, Timeout.InfiniteTimeSpan, Timeout.InfiniteTimeSpan);

        Connect(CancellationToken.None);
        var stop = connecting!;
        var stopping = running.Token.Register(static state => ((CancellationTokenSource)state!).Cancel(), stop);

        try
        {
            watched.TrySetResult(frame =>
            {
                lock (pictures)
                {
                    if (lastPicture is null)
                    {
                        deadline.CancelAfter(Timeout.InfiniteTimeSpan);
                    }

                    lastPicture = time.GetTimestamp();
                    stallClock.Change(pictureStallTimeout, Timeout.InfiniteTimeSpan);
                    Volatile.Write(ref stalled, false);
                    if (TryAudioPosition(frame.RtpTimestamp, out var position))
                    {
                        show(frame.Jpeg, position);
                    }
                }
            });
            await session!;
        }
        catch (OperationCanceledException stopped) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug("The call ended its avatar session ({Reason})", stopped.GetType().Name);
        }
        catch (OperationCanceledException) when (deadline.IsCancellationRequested)
        {
            logger.LogInformation("The live avatar did not produce a picture before the call's startup deadline");
        }
        catch (Exception problem)
        {
            // Provider exceptions can carry credentials and response bodies. Only log the exception type.
            logger.LogWarning("The live avatar stopped ({Reason})", problem.GetType().Name);
        }
        finally
        {
            lock (pictures)
            {
                lastPicture = null;
            }

            sound.Writer.TryComplete();

            // Unregistered first, so a call that ends now cannot reach a source that is already let go.
            await stopping.DisposeAsync();
            stop.Dispose();
            if (!cancellationToken.IsCancellationRequested)
            {
                unavailable();
            }
        }
    }

    #endregion

    #region Private Methods

    private long Ticks(TimeSpan span) => (long)(span.TotalSeconds * time.TimestampFrequency);

    // Called under the gate.
    private void Add(ReadOnlyMemory<byte> pcm)
    {
        if (pcm.IsEmpty)
        {
            holding = false;
            speechSegments.Clear();
            latestSpeech = null;
            firstSpeechPicture = null;
            lastPictureMs = 0;
            heardUntil = time.GetTimestamp();
        }

        if (!sound.Writer.TryWrite(pcm))
        {
            // An avatar that falls behind would show the wrong words. Let this avatar drain and close.
            sound.Writer.TryComplete();
        }
        else if (pcm.IsEmpty)
        {
            pendingClears++;
        }
    }

    private async Task Stream(
        ILiveAvatar avatar, Action<LiveAvatarFrame> show, CancellationToken cancellationToken)
    {
        using var streaming = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        Volatile.Write(ref streamingAudio, true);
        var video = ReadVideo(avatar, show, streaming.Token);
        var speech = SendSpeech(avatar, streaming.Token);
        try
        {
            await await Task.WhenAny(speech, video);
        }
        finally
        {
            Volatile.Write(ref streamingAudio, false);
            await streaming.CancelAsync();
            try
            {
                await Task.WhenAll(speech, video);
            }
            catch (OperationCanceledException stopped) when (!cancellationToken.IsCancellationRequested)
            {
                logger.LogDebug("The avatar stream has stopped ({Reason})", stopped.GetType().Name);
            }
        }
    }

    private async Task SendSpeech(ILiveAvatar avatar, CancellationToken cancellationToken)
    {
        var resample = new AvatarPcm();
        var gathered = new MemoryStream();
        await foreach (var pcm in sound.Reader.ReadAllAsync(cancellationToken))
        {
            if (pcm.IsEmpty)
            {
                resample.Reset();
                await avatar.Interrupt(cancellationToken);
                lock (gate)
                {
                    pendingClears--;
                }

                continue;
            }

            // Speech that is already waiting goes in one message: small messages each cost the provider a round of work.
            gathered.SetLength(0);
            gathered.Write(pcm.Span);
            while (gathered.Length < MostBytesPerMessage && sound.Reader.TryPeek(out var next) && !next.IsEmpty
                && sound.Reader.TryRead(out next))
            {
                gathered.Write(next.Span);
            }

            if (resample.FromCall(gathered.GetBuffer().AsSpan(0, (int)gathered.Length)) is { Length: > 0 } input)
            {
                await avatar.Speak(input, cancellationToken);
            }
        }
    }

    // Called under the gate. Answers which are already queued share one picture clock until speech is cleared.
    private bool RememberSpeech(long answer, long answerByteOffset, int bytes)
    {
        if (latestSpeech is not { } speech || speech.Answer != answer)
        {
            if (speechSegments.Count >= MaxPendingAnswers)
            {
                return false;
            }

            var start = Math.Max(latestSpeech?.End ?? 0, lastPictureMs);
            speech = new(answer, Milliseconds(answerByteOffset), start);
            latestSpeech = speech;
            speechSegments.Enqueue(speech);
        }

        speech.End = speech.Start + Milliseconds(answerByteOffset + bytes) - speech.AnswerOffset;
        return true;
    }

    private static int Milliseconds(long bytes) => (int)(bytes / CallBytesPerMs);

    private bool TryAudioPosition(uint? timestamp, out SpeechPosition? timing)
    {
        lock (gate)
        {
            timing = null;
            if (pendingClears > 0)
            {
                return false;
            }

            if (timestamp is not { } picture || !speechSegments.TryPeek(out var segment) || dropping)
            {
                return true;
            }

            // Presentation timestamps share the provider's picture clock, with an arbitrary starting value.
            firstSpeechPicture ??= picture;
            var elapsed = Math.Max(0, unchecked((int)(picture - firstSpeechPicture.Value))) / RtpTicksPerMillisecond;
            if (elapsed < lastPictureMs)
            {
                elapsed = lastPictureMs;
            }

            lastPictureMs = elapsed;
            while (speechSegments.Count > 1 && elapsed >= segment.End)
            {
                speechSegments.Dequeue();
                segment = speechSegments.Peek();
            }

            var position = Math.Clamp(elapsed, segment.Start, segment.End) - segment.Start;
            timing = new(segment.Answer, segment.AnswerOffset + position);
            return true;
        }
    }

    private static async Task ReadVideo(
        ILiveAvatar avatar, Action<LiveAvatarFrame> show, CancellationToken cancellationToken)
    {
        await foreach (var frame in avatar.Video(cancellationToken))
        {
            show(frame);
        }
    }

    #endregion

    #region Nested Types

    public readonly record struct SpeechPosition(long Answer, int Milliseconds);

    private sealed record SpeechSegment(long Answer, int AnswerOffset, int Start)
    {
        #region Properties

        public int End { get; set; } = Start;

        #endregion
    }

    #endregion
}
