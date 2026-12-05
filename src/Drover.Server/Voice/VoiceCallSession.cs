namespace Drover.Server.Voice;

/// <summary>
/// One live call between a person's socket and a speech-to-speech model. Three things run side by side: the
/// person's audio and commands go up to the model, the model's audio and words come down, and one sender writes
/// to the socket from a bounded queue. Whichever of them finishes first ends the call. Audio passes through and is
/// never kept; the words are added to the conversation after each exchange, in a short transaction of their own.
/// A model that hands its work over (<see cref="CallPlan.HandsWorkOver"/>) answers nothing of substance itself: what
/// the person asked becomes their message, the bot answers it in a run, and the run's reply is given to the model to
/// say. The run is waited for beside the call and never holds it up.
/// </summary>
public sealed class VoiceCallSession(
    CallPlan plan,
    IRealtimeVoiceSession model,
    WebSocket socket,
    VoiceService voice,
    TimeProvider time,
    ILogger logger)
{
    #region Private Fields

    /// <summary>About five seconds of audio. A client sends far smaller frames; a larger one is not audio from a microphone.</summary>
    public const int MaxAudioFrameBytes = 256 * 1024;

    public const int MaxTextFrameBytes = 1024;

    /// <summary>How many frames may wait for a slow client before the call is dropped instead of held in memory.</summary>
    public const int MaxQueuedFrames = 512;

    public const string RunStarted = "The bot started working in this conversation, so the call ended.";

    public const string ConversationGone = "This conversation is no longer available, so the call ended.";

    public const string ClientTooSlow = "The connection could not keep up with the call, so it ended.";

    public const string FrameTooLarge = "The call received something that is not microphone audio, so it ended.";

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly TimeSpan closeWait = TimeSpan.FromSeconds(5);

    private static readonly TimeSpan limitCheck = TimeSpan.FromSeconds(1);

    private readonly Channel<Frame> outgoing = Channel.CreateBounded<Frame>(
        new BoundedChannelOptions(MaxQueuedFrames) { SingleReader = true, FullMode = BoundedChannelFullMode.Wait });

    // Written by whichever side ends the call first. The first reason given stands.
    private string? endReason;

    private string? failure;

    private string? personWaiting;

    private string? botWaiting;

    private long inputTokens;

    private long outputTokens;

    private int exchanges;

    private int cardsInTurn;

    // The runs waited for on behalf of work the model handed over.
    private readonly List<Task> works = [];

    // After work was handed over, what the model says is about that work until the person speaks again.
    private bool speakingOfWork;

    private CallAvatar? avatar;

    private byte[]? pendingAvatarFrame;

    // Guards the ready flag and the placeholder together, so the ready frame is always queued before any picture.
    private readonly object frameGate = new();

    private bool readyQueued;

    #endregion

    #region Public Methods

    internal void UseAvatar(CallAvatar? liveAvatar) => avatar = liveAvatar;

    /// <summary>
    /// Runs the call until someone hangs up, the provider ends it, the time limit is reached, or
    /// <paramref name="cancellationToken"/> fires (the client went away, the server is stopping, the session was
    /// signed out). Then writes what was said last, says why the call ended, and closes the socket.
    /// </summary>
    public async Task Run(CancellationToken stopping, CancellationToken cancellationToken)
    {
        var started = time.GetTimestamp();
        var began = time.GetUtcNow();
        using var running = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        using var sendStop = new CancellationTokenSource();
        var sending = Send(sendStop.Token);
        var avatarReady = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var showingAvatar = avatar?.Run(frame =>
        {
            QueueAvatarFrame(frame);
            if (avatarReady.TrySetResult())
            {
                logger.LogInformation("Live call in thread {ThreadId} received its first usable avatar picture in {ElapsedMs} ms",
                    plan.ThreadId, (long)time.GetElapsedTime(started).TotalMilliseconds);
            }
        }, () =>
        {
            AvatarUnavailable();
            avatarReady.TrySetResult();
        }, running.Token);
        var ready = showingAvatar is null ? Task.CompletedTask : avatarReady.Task;
        Task[] sides = [Upstream(ready, running.Token), Downstream(ready, running.Token), Limit(began, running.Token)];

        try
        {
            await await Task.WhenAny(sides);
        }
        catch (OperationCanceledException stopped)
        {
            logger.LogDebug("The live call in thread {ThreadId} was stopped ({Reason})", plan.ThreadId, stopped.GetType().Name);
            End(stopping.IsCancellationRequested ? VoiceCallEndReasons.Server : VoiceCallEndReasons.HungUp);
        }
        catch (Exception problem) when (problem is WebSocketException or IOException)
        {
            logger.LogInformation("The live call in thread {ThreadId} lost its connection ({Reason})", plan.ThreadId, problem.GetType().Name);
            End(VoiceCallEndReasons.HungUp);
        }
        catch (ModelProviderException problem)
        {
            logger.LogWarning("The live call in thread {ThreadId} failed at the provider: {Failure}", plan.ThreadId, problem.Failure);
            failure ??= problem.Message;
            End(VoiceCallEndReasons.Provider);
        }

        await running.CancelAsync();
        await Settle(sides);
        if (showingAvatar is not null)
        {
            await Settle([showingAvatar]);
        }
        await Finish(sending, sendStop);

        // Waiting for a run stops with the call; the run itself goes on, and its reply is in the conversation.
        await Settle(works);
        logger.LogInformation(
            "Live call in thread {ThreadId} ended ({Reason}) after {Seconds} s and {Exchanges} exchanges; {InputTokens} tokens in, {OutputTokens} out",
            plan.ThreadId,
            endReason,
            (long)time.GetElapsedTime(started).TotalSeconds,
            exchanges,
            inputTokens,
            outputTokens);
    }

    #endregion

    #region The Three Sides

    /// <summary>The person's side: microphone audio as binary frames, and interrupt or hang up as JSON.</summary>
    private async Task Upstream(Task avatarReady, CancellationToken cancellationToken)
    {
        var buffer = new byte[MaxAudioFrameBytes];

        while (true)
        {
            var filled = 0;
            ValueWebSocketReceiveResult received;

            do
            {
                if (filled == buffer.Length)
                {
                    failure = FrameTooLarge;
                    End(VoiceCallEndReasons.Server);
                    return;
                }

                received = await socket.ReceiveAsync(buffer.AsMemory(filled), cancellationToken);
                filled += received.Count;
            }
            while (!received.EndOfMessage);

            if (received.MessageType is WebSocketMessageType.Close)
            {
                End(VoiceCallEndReasons.HungUp);
                return;
            }

            if (received.MessageType is WebSocketMessageType.Binary)
            {
                if (filled > 0 && avatarReady.IsCompletedSuccessfully)
                {
                    await model.SendAudio(buffer.AsMemory(0, filled), cancellationToken);
                }

                continue;
            }

            if (filled > MaxTextFrameBytes || ReadCommand(buffer.AsSpan(0, filled)) is not { } command)
            {
                continue;
            }

            if (command.Type is VoiceCallMessages.Hangup)
            {
                End(VoiceCallEndReasons.HungUp);
                return;
            }

            if (command.Type is VoiceCallMessages.Interrupt)
            {
                avatar?.Interrupt();
                await model.Interrupt(Math.Max(0, command.HeardMs ?? 0), cancellationToken);
            }
        }
    }

    /// <summary>The model's side: its audio goes straight down, its words go down and into the conversation.</summary>
    private async Task Downstream(Task avatarReady, CancellationToken cancellationToken)
    {
        await avatarReady.WaitAsync(cancellationToken);
        if (!Queue(new VoiceCallFrame(VoiceCallMessages.Ready)
        {
            Model = plan.Model,
            Voice = plan.Voice,
            MaxMinutes = plan.MaxMinutes,
        }))
        {
            return;
        }

        // The ready frame is queued, so a picture that arrived before it may now be queued behind it.
        lock (frameGate)
        {
            readyQueued = true;
            if (pendingAvatarFrame is not null)
            {
                QueueAvatarPlaceholder();
            }
        }

        await foreach (var happened in model.Read(cancellationToken))
        {
            var goesOn = happened switch
            {
                RealtimeAudioOut audio => QueueAudio(audio.Samples),
                RealtimePersonStartedSpeaking => await PersonStarted(cancellationToken),
                RealtimePersonSaid said => await PersonSaid(said.Text, cancellationToken),
                RealtimeBotSaying saying => Queue(new VoiceCallFrame(VoiceCallMessages.BotSaying) { Text = saying.Text }),
                RealtimeBotSaid said => await BotSaid(said.Text, cancellationToken),
                RealtimeWorkHandedOver work => HandedOver(work.WorkId, cancellationToken),
                RealtimeToolRequested requested => await ToolRequested(requested, cancellationToken),
                RealtimeTurnUsage usage => Count(usage),
                RealtimeFailed failed => HandleProviderError(failed),
                _ => true,
            };

            if (!goesOn)
            {
                return;
            }
        }

        End(VoiceCallEndReasons.Provider);
    }

    /// <summary>
    /// Ends the call at the server's limit, when it has one. The clock is read once a second, so the limit follows
    /// the server's clock and not a timer set when the call began.
    /// </summary>
    private async Task Limit(DateTimeOffset began, CancellationToken cancellationToken)
    {
        if (plan.MaxMinutes is not { } minutes)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            return;
        }

        using var tick = new PeriodicTimer(limitCheck);

        while (time.GetUtcNow() - began < TimeSpan.FromMinutes(minutes))
        {
            await tick.WaitForNextTickAsync(cancellationToken);
        }

        End(VoiceCallEndReasons.TimeLimit);
    }

    /// <summary>The only writer to the socket.</summary>
    private async Task Send(CancellationToken cancellationToken)
    {
        await foreach (var frame in outgoing.Reader.ReadAllAsync(cancellationToken))
        {
            if (frame.AvatarVideo)
            {
                var jpeg = Interlocked.Exchange(ref pendingAvatarFrame, null);
                await SendNow(new VoiceCallFrame(VoiceCallMessages.AvatarFrame) { Jpeg = jpeg }, cancellationToken);
                continue;
            }

            await socket.SendAsync(
                frame.Bytes,
                frame.Binary ? WebSocketMessageType.Binary : WebSocketMessageType.Text,
                endOfMessage: true,
                cancellationToken);
        }
    }

    #endregion

    #region Words

    /// <summary>
    /// A reply still waiting for the words it answered is written now: the person is speaking again, so those words
    /// are not coming.
    /// </summary>
    private async Task<bool> PersonStarted(CancellationToken cancellationToken)
    {
        cardsInTurn = 0;
        return Queue(new VoiceCallFrame(VoiceCallMessages.PersonStarted)) && await Write(null, Take(ref botWaiting), cancellationToken);
    }

    /// <summary>
    /// Some providers write down what the person said only after the bot has answered it. A reply that is waiting
    /// is that answer, so the two are written together in the order they were spoken.
    /// </summary>
    private async Task<bool> PersonSaid(string text, CancellationToken cancellationToken)
    {
        cardsInTurn = 0;
        // The client hears the bot again from here, so the avatar speaks again too.
        avatar?.Resume();

        if (!Queue(new VoiceCallFrame(VoiceCallMessages.PersonSaid) { Text = text }))
        {
            return false;
        }

        if (plan.HandsWorkOver)
        {
            return await NextExchange(text, cancellationToken);
        }

        if (botWaiting is not null)
        {
            return await Write(text, Take(ref botWaiting), cancellationToken);
        }

        personWaiting = personWaiting is null ? text : $"{personWaiting} {text}";
        return true;
    }

    private async Task<bool> BotSaid(string text, CancellationToken cancellationToken)
    {
        avatar?.Resume();

        if (!Queue(new VoiceCallFrame(VoiceCallMessages.BotSaid) { Text = text }))
        {
            return false;
        }

        if (plan.HandsWorkOver)
        {
            // What the model says about handed-over work is the run's reply in other words, and that is already written.
            botWaiting = speakingOfWork ? botWaiting : botWaiting is null ? text : $"{botWaiting} {text}";
            return true;
        }

        if (personWaiting is not null)
        {
            return await Write(Take(ref personWaiting), text, cancellationToken);
        }

        // An earlier reply that never got its words is written before this one takes its place.
        var written = await Write(null, Take(ref botWaiting), cancellationToken);
        botWaiting = text;
        return written;
    }

    /// <summary>
    /// With a model that hands work over, an exchange is only known to be small talk once the next one begins: until
    /// then its words may turn out to be what work was asked with. So it is written when the person speaks again,
    /// and words that follow words with no answer between them are one thing said.
    /// </summary>
    private async Task<bool> NextExchange(string text, CancellationToken cancellationToken)
    {
        speakingOfWork = false;

        if (botWaiting is null)
        {
            personWaiting = personWaiting is null ? text : $"{personWaiting} {text}";
            return true;
        }

        var written = await Write(Take(ref personWaiting), Take(ref botWaiting), cancellationToken);
        personWaiting = text;
        return written;
    }

    /// <summary>
    /// The model handed work over. What the person said since the last exchange is what they asked, and it goes to
    /// the bot as their message. Work handed over a second time for the same words adds nothing while the first is
    /// still being done.
    /// </summary>
    private bool HandedOver(string workId, CancellationToken cancellationToken)
    {
        var asked = Take(ref personWaiting);
        botWaiting = null;
        speakingOfWork = true;
        works.RemoveAll(work => work.IsCompletedSuccessfully);

        if (asked is not null || works.Count == 0)
        {
            works.Add(Work(workId, asked, cancellationToken));
        }

        return true;
    }

    private async Task Work(string workId, string? asked, CancellationToken cancellationToken)
    {
        await foreach (var outcome in voice.DoWork(plan, asked, cancellationToken))
        {
            await model.Report(workId, outcome, cancellationToken);
        }
    }

    private async Task<bool> ToolRequested(RealtimeToolRequested requested, CancellationToken cancellationToken)
    {
        if (personWaiting is not null && !await Write(Take(ref personWaiting), null, cancellationToken))
        {
            return false;
        }

        var outcome = await voice.ShowCallCard(plan, requested.CallId, requested.Name, requested.Arguments, cardsInTurn, cancellationToken);

        if (outcome.Write is not CallWrite.Written)
        {
            failure = outcome.Write switch
            {
                CallWrite.RunActive => RunStarted,
                CallWrite.Gone => ConversationGone,
                _ => null,
            };
            End(VoiceCallEndReasons.Server);
            return false;
        }

        if (outcome.Shown)
        {
            cardsInTurn++;
        }

        await model.SendToolResult(requested.CallId, outcome.Output, cancellationToken);
        return true;
    }

    private bool HandleProviderError(RealtimeFailed failed)
    {
        logger.LogWarning(
            "The live call in thread {ThreadId} through connection {ConnectionId} received a provider error ({Failure}, code: {ErrorCode})",
            plan.ThreadId,
            plan.ConnectionId,
            failed.Failure,
            failed.Code ?? "unknown");
        return Queue(new VoiceCallFrame(VoiceCallMessages.Failed) { Message = failed.Message });
    }

    /// <summary>False when the conversation can no longer take the call's words, which ends the call.</summary>
    private async Task<bool> Write(string? person, string? bot, CancellationToken cancellationToken)
    {
        if (person is null && bot is null)
        {
            return true;
        }

        var written = await voice.RecordExchange(plan, person, bot, cancellationToken);

        if (written is CallWrite.Written)
        {
            exchanges++;
            return true;
        }

        // The bot is working on what the call handed it: small talk meanwhile is said and not kept.
        if (written is CallWrite.RunActive && plan.HandsWorkOver)
        {
            return true;
        }

        failure = written switch
        {
            CallWrite.RunActive => RunStarted,
            CallWrite.Gone => ConversationGone,
            _ => null,
        };
        End(VoiceCallEndReasons.Server);
        return false;
    }

    private bool Count(RealtimeTurnUsage usage)
    {
        inputTokens += usage.InputTokens;
        outputTokens += usage.OutputTokens;
        return true;
    }

    private static string? Take(ref string? waiting)
    {
        var taken = waiting;
        waiting = null;
        return taken;
    }

    #endregion

    #region Ending

    private void End(string reason) => Interlocked.CompareExchange(ref endReason, reason, null);

    /// <summary>Waits for the sides to stop. Each was cancelled, so what they throw now is only that.</summary>
    private async Task Settle(IReadOnlyList<Task> sides)
    {
        foreach (var side in sides)
        {
            try
            {
                await side;
            }
            catch (Exception stopped) when (stopped is OperationCanceledException or WebSocketException or IOException or ModelProviderException)
            {
                logger.LogDebug("A side of the live call in thread {ThreadId} stopped ({Reason})", plan.ThreadId, stopped.GetType().Name);
            }
        }
    }

    /// <summary>
    /// Writes the words still waiting, tells the client why the call ended, and closes the socket. The caller's
    /// token is already cancelled, so this runs on a short time limit of its own: what a person said on a call that
    /// was cut off is still theirs to keep.
    /// </summary>
    private async Task Finish(Task sending, CancellationTokenSource sendStop)
    {
        using var closing = new CancellationTokenSource(closeWait, time);

        try
        {
            // What is already queued (the last words) is still sent, for as long as the closing time allows.
            outgoing.Writer.TryComplete();
            sendStop.CancelAfter(closeWait);
            await sending;
        }
        catch (Exception stopped) when (stopped is OperationCanceledException or WebSocketException or IOException)
        {
            logger.LogDebug("The sender of the live call in thread {ThreadId} stopped ({Reason})", plan.ThreadId, stopped.GetType().Name);
        }

        try
        {
            var (person, bot) = (Take(ref personWaiting), Take(ref botWaiting));

            if ((person ?? bot) is not null && await voice.RecordExchange(plan, person, bot, closing.Token) is CallWrite.Written)
            {
                exchanges++;
            }

            if (socket.State is not (WebSocketState.Open or WebSocketState.CloseReceived))
            {
                return;
            }

            if (failure is not null)
            {
                await SendNow(new VoiceCallFrame(VoiceCallMessages.Failed) { Message = failure }, closing.Token);
            }

            await SendNow(new VoiceCallFrame(VoiceCallMessages.Ended) { Reason = endReason ?? VoiceCallEndReasons.Server }, closing.Token);
            await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, closing.Token);
        }
        catch (Exception stopped) when (stopped is OperationCanceledException or WebSocketException or IOException)
        {
            logger.LogInformation("The live call in thread {ThreadId} could not be closed cleanly ({Reason})", plan.ThreadId, stopped.GetType().Name);
        }
    }

    private Task SendNow(VoiceCallFrame frame, CancellationToken cancellationToken) =>
        socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(frame, json), WebSocketMessageType.Text, endOfMessage: true, cancellationToken);

    #endregion

    #region Frames

    private bool QueueAudio(ReadOnlyMemory<byte> samples)
    {
        avatar?.Speak(samples);
        return Queue(new Frame(samples, Binary: true));
    }

    private void QueueAvatarFrame(byte[] jpeg)
    {
        lock (frameGate)
        {
            // Replace the waiting picture until the sender reaches its queue entry. Before the ready frame is
            // queued the picture is only held, so the ready frame is always the first frame written.
            if (Interlocked.Exchange(ref pendingAvatarFrame, jpeg) is null && readyQueued)
            {
                QueueAvatarPlaceholder();
            }
        }
    }

    // Called under the gate. Writes the queue entry that makes the sender send the waiting picture.
    private void QueueAvatarPlaceholder()
    {
        if (!outgoing.Writer.TryWrite(new Frame(default, Binary: false, AvatarVideo: true)))
        {
            Volatile.Write(ref pendingAvatarFrame, null);
        }
    }

    private void AvatarUnavailable()
    {
        var message = new VoiceCallFrame(VoiceCallMessages.AvatarUnavailable);
        outgoing.Writer.TryWrite(new Frame(JsonSerializer.SerializeToUtf8Bytes(message, json), Binary: false));
    }

    private bool Queue(VoiceCallFrame frame) => Queue(new Frame(JsonSerializer.SerializeToUtf8Bytes(frame, json), Binary: false));

    /// <summary>False when the client has fallen so far behind that the queue is full: the call is dropped, not buffered.</summary>
    private bool Queue(Frame frame)
    {
        if (outgoing.Writer.TryWrite(frame))
        {
            return true;
        }

        failure = ClientTooSlow;
        End(VoiceCallEndReasons.Server);
        return false;
    }

    /// <summary>A frame that is not one of the two commands is ignored, as an unknown command is.</summary>
    private VoiceCallFrame? ReadCommand(ReadOnlySpan<byte> text)
    {
        try
        {
            return JsonSerializer.Deserialize<VoiceCallFrame>(text, json);
        }
        catch (JsonException unreadable)
        {
            logger.LogDebug("The live call in thread {ThreadId} ignored a text frame ({Reason})", plan.ThreadId, unreadable.GetType().Name);
            return null;
        }
    }

    #endregion

    #region Nested Types

    private readonly record struct Frame(ReadOnlyMemory<byte> Bytes, bool Binary, bool AvatarVideo = false);

    #endregion
}
