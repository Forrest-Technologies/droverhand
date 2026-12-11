namespace Drover.Server.Voice.Avatars;

/// <summary>
/// Feeds only the bot's speech into the avatar, independently of the call's voice and transcript. The avatar has to
/// say exactly what the person hears, when they hear it: speech the client drops after an interruption is not sent,
/// and when the bot has been quiet for longer than everything already sent takes to say, anything the avatar still
/// holds is stale and is cleared before the next words, so each answer starts in step with the call's voice.
/// A face takes a moment to start saying what it is given. A provider that says when its face is talking gives each
/// picture its place in the speech from that: the place advances with the picture clock only while the face talks.
/// A provider that does not say is taken to start at the first picture after the speech was sent.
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

    /// <summary>How long a face that says when it talks may take to start, before it is taken not to say.</summary>
    private static readonly TimeSpan talkingReportTimeout = TimeSpan.FromSeconds(2);

    /// <summary>Speech sent this recently may not have reached a face that has just gone quiet.</summary>
    private static readonly TimeSpan speechInFlight = TimeSpan.FromMilliseconds(250);

    /// <summary>How far the measured place in the speech may be from where a run of speech began and still be that start.</summary>
    private const int BurstToleranceMs = 250;

    private const int MaxBursts = 64;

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

    // How far into the speech sent since the last clear the pictures are. For a face that says when it talks,
    // this is how much of that speech it has said.
    private int lastPictureMs;

    // The same, on the picture clock, so that many short steps do not round away.
    private long saidTicks;

    // The last picture of a talking face, or null while the face is quiet.
    private uint? lastTalkingPicture;

    // The place in the speech of the last picture of a talking face.
    private SpeechPosition? said;

    // Where each run of speech sent after a pause began. A face that was quiet starts talking at one of these.
    private readonly Queue<int> bursts = [];

    // When speech the face has not started saying was first sent to it.
    private long? unsaidSentAt;

    private long lastSpeechSentAt;

    // A face that reports talking but never did after speech was sent is timed like one that does not report.
    private bool talkingUnreported;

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

            if (answer > 0 && now > heardUntil && bursts.Count < MaxBursts)
            {
                // Nothing is waiting to be said, so the face may have gone quiet and start again from here.
                bursts.Enqueue(latestSpeech?.End ?? 0);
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
                    if (TryAudioPosition(frame, out var position))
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
            ForgetWhatWasSaid();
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
                lock (gate)
                {
                    lastSpeechSentAt = time.GetTimestamp();
                    if (latestSpeech is { } newest && lastPictureMs < newest.End)
                    {
                        unsaidSentAt ??= lastSpeechSentAt;
                    }
                }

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

    private bool TryAudioPosition(LiveAvatarFrame frame, out SpeechPosition? timing)
    {
        lock (gate)
        {
            timing = null;
            if (pendingClears > 0)
            {
                return false;
            }

            if (frame.RtpTimestamp is not { } picture || dropping)
            {
                lastTalkingPicture = null;
                return true;
            }

            if (frame.Speaking is { } talking && !talkingUnreported)
            {
                timing = talking ? Talking(picture) : Quiet();
                return true;
            }

            if (!speechSegments.TryPeek(out var segment))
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

    // Called under the gate, for a picture of a face that is saying what it was given.
    private SpeechPosition? Talking(uint picture)
    {
        if (latestSpeech is not { } newest)
        {
            // The silence that starts a session, or speech that was cleared: nothing the call's voice says.
            lastTalkingPicture = null;
            return said;
        }

        if (lastTalkingPicture is { } last)
        {
            saidTicks += Math.Max(0, unchecked((int)(picture - last)));
        }
        else
        {
            saidTicks = (long)StartOfTalking((int)(saidTicks / RtpTicksPerMillisecond)) * RtpTicksPerMillisecond;
            if (unsaidSentAt is { } sent && logger.IsEnabled(LogLevel.Debug))
            {
                logger.LogDebug("The live avatar started saying speech {ElapsedMs} ms after it was sent",
                    (long)time.GetElapsedTime(sent).TotalMilliseconds);
            }
        }

        lastTalkingPicture = picture;
        unsaidSentAt = null;

        // A face cannot have said more than it was given, however late it says it stopped.
        saidTicks = Math.Min(saidTicks, (long)newest.End * RtpTicksPerMillisecond);
        return said = PlaceInSpeech();
    }

    // Called under the gate, for a picture of a face that is saying nothing.
    private SpeechPosition? Quiet()
    {
        if (latestSpeech is not { } newest)
        {
            lastTalkingPicture = null;
            return said;
        }

        var stoppedTalking = lastTalkingPicture is not null;
        lastTalkingPicture = null;
        if (stoppedTalking && time.GetElapsedTime(lastSpeechSentAt) >= speechInFlight)
        {
            // It stopped because it has said all it was given, whatever the picture clock made of it.
            saidTicks = (long)newest.End * RtpTicksPerMillisecond;
            unsaidSentAt = null;
            return said = PlaceInSpeech();
        }

        if (lastPictureMs >= newest.End)
        {
            return said;
        }

        if (unsaidSentAt is { } sent && time.GetElapsedTime(sent) >= talkingReportTimeout)
        {
            logger.LogWarning("The live avatar did not say when it started talking, so its pictures are timed from when speech was sent");
            talkingUnreported = true;
            speechSegments.Clear();
            latestSpeech = null;
            firstSpeechPicture = null;
            lastPictureMs = 0;
            ForgetWhatWasSaid();
        }

        // Speech is waiting to be said. This picture belongs to none of it, and is shown as it comes.
        return null;
    }

    // Called under the gate. The place in the speech of how much the face has said.
    private SpeechPosition PlaceInSpeech()
    {
        lastPictureMs = (int)(saidTicks / RtpTicksPerMillisecond);
        var segment = speechSegments.Peek();
        while (speechSegments.Count > 1 && lastPictureMs >= segment.End)
        {
            speechSegments.Dequeue();
            segment = speechSegments.Peek();
        }

        return new(segment.Answer, segment.AnswerOffset + Math.Clamp(lastPictureMs, segment.Start, segment.End) - segment.Start);
    }

    // Called under the gate. A face that was quiet starts with speech that was sent after a pause. When what it has
    // said so far is close to where such speech began, that is where it is.
    private int StartOfTalking(int saidMs)
    {
        while (bursts.TryPeek(out var began) && began < saidMs - BurstToleranceMs)
        {
            bursts.Dequeue();
        }

        return bursts.TryPeek(out var start) && start <= saidMs + BurstToleranceMs ? bursts.Dequeue() : saidMs;
    }

    // Called under the gate.
    private void ForgetWhatWasSaid()
    {
        saidTicks = 0;
        lastTalkingPicture = null;
        said = null;
        bursts.Clear();
        unsaidSentAt = null;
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
