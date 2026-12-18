namespace Drover.Presentation.ViewModels.Chat;

/// <summary>Where a live call stands. Each state a call can be in has one word (<see cref="VoiceWords.State"/>).</summary>
public enum CallState
{
    /// <summary>There is no call and nothing to show.</summary>
    None,

    /// <summary>The call was asked for and did not start: the surface says why.</summary>
    NotStarted,

    Connecting,
    Listening,
    Thinking,
    Speaking,
    Muted,
    Ended,
}


/// <summary>
/// A live call with a bot, as on a phone: the person talks, the bot answers aloud, and either may talk over the
/// other. The call itself is the server's, between it and the speech model; this carries the microphone to it and
/// its voice to the loudspeaker, and shows where the call stands. What is said becomes ordinary messages of the
/// conversation, written by the server. No sound is kept.
/// </summary>
public sealed class CallViewModel : ObservableObject, IAsyncDisposable
{
    #region Private Fields

    /// <summary>How long the microphone is ignored after the bot starts speaking, where the device cancels no echo.</summary>
    public static readonly TimeSpan EchoGuard = TimeSpan.FromMilliseconds(600);

    private static readonly TimeSpan goodbyeWait = TimeSpan.FromSeconds(2);

    private static readonly TimeSpan avatarStall = TimeSpan.FromSeconds(4);

    private static readonly TimeSpan avatarFrameWindow = TimeSpan.FromSeconds(1);

    private static readonly TimeSpan avatarPlaybackTimeout = TimeSpan.FromMilliseconds(500);

    private static readonly TimeSpan avatarFrameTick = TimeSpan.FromMilliseconds(25);

    /// <summary>How long an answer's voice waits for the live face to start saying it, before it plays without it.</summary>
    public static readonly TimeSpan FaceWait = TimeSpan.FromSeconds(1);

    // About four seconds of microphone. A socket that falls further behind loses the oldest of it.
    private const int MostFramesWaiting = 200;

    private const int MostAvatarFramesWaiting = 25;

    private const int MostAvatarAnswersRemembered = 8;

    private readonly SpaceVoice voice;

    private readonly DroverApi api;

    private readonly SessionState session;

    private readonly IAudioCapture capture;

    private readonly IAudioPlayback playback;

    private readonly CallConnection connection;

    private readonly IUiThread ui;

    private readonly TimeProvider time;

    private readonly ILogger<CallViewModel> logger;

    private VoiceCall? call;

    private IAsyncDisposable? microphone;

    private IAudioOutput? audio;

    private Channel<ReadOnlyMemory<byte>>? outgoing;

    private CancellationTokenSource? calling;

    private Task reading = Task.CompletedTask;

    private Task sending = Task.CompletedTask;

    private ITimer? clock;

    private ITimer? avatarFrameClock;

    private long connectedAt;

    private long lastAvatarFrameAt;

    private AvatarPlaybackProgress? avatarPlayback;

    private long? avatarLeadSince;

    private UnexpectedAvatarAnswer? unexpectedAvatarAnswer;

    private long? avatarAnswerAlias;

    private long audioFrameOrdinal;

    private long queuedAudioBytes;

    private readonly List<WaitingAvatarFrame> waitingAvatarFrames = [];

    // A live face starts saying an answer a moment after the voice arrives. Until its first picture of the answer,
    // the answer's sound is kept here and not played, so the voice and the lips start together.
    private readonly List<ReadOnlyMemory<byte>> heldVoice = [];

    // The answer whose sound is being kept for the face, or null when sound goes straight to the loudspeaker.
    private long? heldAnswer;

    private ITimer? faceWaitClock;

    // The face did not start on the last answer in time. Sound is not kept for it again until it shows a picture of
    // an answer, so a face that never says where its pictures belong costs one wait and no more.
    private bool faceMissedVoice;

    private readonly Dictionary<long, int> avatarAnswerStarts = [];

    private readonly List<long> avatarAnswerOrder = [];

    private readonly StringBuilder botWordsBuilder = new();

    private int avatarTickQueued;

    private int? maxMinutes;

    private CallState state;

    private volatile bool muted;

    private volatile bool live;

    // The time the loudspeaker last started, as a timestamp of the clock, or zero when no guard is running.
    private long guardedFrom;

    // An answer is being spoken: from its first sound or words until all of it has been played.
    private bool answering;

    private bool answerWhole;

    // After the person talked over the bot, what is left of that answer is not played.
    private bool droppingAnswer;

    private int answerStartedAt;

    private int? currentAnswerStart;

    private bool nextAudioStartsAnswer = true;

    private string elapsed = string.Empty;

    #endregion

    #region Constructors

    public CallViewModel(
        SpaceVoice voice,
        DroverApi api,
        SessionState session,
        IAudioCapture capture,
        IAudioPlayback playback,
        CallConnection connection,
        IUiThread ui,
        TimeProvider time,
        ILogger<CallViewModel> logger)
    {
        (this.voice, this.api, this.session, this.capture, this.playback) = (voice, api, session, capture, playback);
        (this.connection, this.ui, this.time, this.logger) = (connection, ui, time, logger);
        voice.Changed += OptionsChanged;
    }

    #endregion

    #region Properties

    /// <summary>
    /// The Call button shows wherever the microphone button of a message shows or a model can hold a live call, on
    /// a device that can record and play.
    /// </summary>
    public bool OffersCall => capture.IsAvailable && playback.IsAvailable && (voice.CanListen || voice.HasLive);

    /// <summary>Where the call stands. Muted takes the place of listening while the microphone is off.</summary>
    public CallState State => state is CallState.Listening && muted ? CallState.Muted : state;

    /// <summary>True while the surface has something to show.</summary>
    public bool Active => state is not CallState.None;

    /// <summary>True from the moment a call is asked for until it is over.</summary>
    public bool InCall => state is CallState.Connecting or CallState.Listening or CallState.Thinking or CallState.Speaking;

    /// <summary>The state in one word, read out once when it changes.</summary>
    public string StateWord => VoiceWords.State(State);

    /// <summary>How long the call has been connected, as a clock shows it. Empty before it connects.</summary>
    public string Elapsed => elapsed;

    /// <summary>Why the call did not start, why it ended, or what failed while it goes on. Null when nothing did.</summary>
    public string? Problem { get; private set; }

    /// <summary>True when the call did not start for want of a model: the surface links to where one is connected.</summary>
    public bool NeedsModel { get; private set; }

    public BotSummary? Bot { get; private set; }

    public string? PictureAddress =>
        Bot?.Avatar?.FileId is { } fileId
            ? api.FileAddress(session.Space!.Id, fileId)
            : null;

    public string? SheetAddress =>
        Bot?.Avatar?.SheetFileId is { } sheet
            ? api.FileAddress(session.Space!.Id, sheet)
            : null;

    public SpriteSheetBody? Sheet => Bot?.Avatar?.Sheet;

    public byte[]? AvatarFrame { get; private set; }

    public string? AvatarNote { get; private set; }

    public Guid? ThreadId { get; private set; }

    public bool Muted => muted;

    /// <summary>True while the bot's live video is asked for. A call starts with it only from Video call.</summary>
    public bool VideoOn { get; private set; }

    /// <summary>The call can show this bot's live face: the bot has one, and this device shows moving pictures.</summary>
    public bool OffersVideo => Bot is { } bot && OffersVideoWith(bot);

    public string VideoLabel => VideoOn ? VoiceWords.TurnVideoOff : VoiceWords.TurnVideoOn;

    /// <summary>True while the words of the exchange under way are shown. Hidden until asked for.</summary>
    public bool WordsShown { get; private set; }

    /// <summary>True while the surface is a bar above the conversation.</summary>
    public bool Shrunk { get; private set; }

    /// <summary>What the person last said, as the speech model wrote it down.</summary>
    public string PersonWords { get; private set; } = string.Empty;

    /// <summary>What the bot is saying, or last said.</summary>
    public string BotWords { get; private set; } = string.Empty;

    public string MuteLabel => muted ? VoiceWords.Unmute : VoiceWords.Mute;

    public string WordsLabel => WordsShown ? VoiceWords.HideWords : VoiceWords.ShowWords;

    public string ShrinkLabel => Shrunk ? VoiceWords.ExpandCall : VoiceWords.ShrinkCall;

    #endregion

    #region Public Methods

    /// <summary>Reads what the space can call with, once.</summary>
    public Task Open() => voice.Load();

    /// <summary>The Video call button shows beside Call for a bot with a live face, on a device that shows it.</summary>
    public bool OffersVideoWith(BotSummary bot) => bot.Avatar?.LiveFace is true && connection.ShowLiveAvatar?.Invoke() is true;

    /// <summary>
    /// Calls the bot of a conversation, with its live video when <paramref name="video"/> is true and the bot has a
    /// face. The server is asked first, so a call it would not take is said in its own sentence and nothing is opened;
    /// the microphone is asked for only once the call is connected. Asked again during a call, the surface comes back,
    /// and a video call asked for during a voice call turns the video on.
    /// </summary>
    public async Task Start(BotSummary bot, Guid? threadId, bool video = false)
    {
        if (InCall)
        {
            Shrunk = false;
            Changed();

            if (video && !VideoOn)
            {
                await ToggleVideo();
            }

            return;
        }

        await Release();
        (Bot, ThreadId, Problem, NeedsModel, maxMinutes) = (bot, threadId, null, false, null);
        VideoOn = video && OffersVideoWith(bot);
        var askedVideo = VideoOn;
        (PersonWords, BotWords, elapsed, muted, WordsShown, Shrunk) = (string.Empty, string.Empty, string.Empty, false, false, false);
        botWordsBuilder.Clear();
        (answering, answerWhole, droppingAnswer) = (false, false, false);
        Show(CallState.Connecting);

        if (session.Space?.Id is not { } space || threadId is not { } thread)
        {
            Refuse(VoiceWords.CallNotConnected);
            return;
        }

        var asked = calling = new();
        var leaving = asked.Token;

        try
        {
            // Each step's result is kept only if the person has not hung up while it was on its way.
            var connected = await api.OpenCall(
                space,
                thread,
                connection.Connect,
                liveAvatar: askedVideo,
                narrowAvatar: connection.UseNarrowAvatarVideo?.Invoke() is true,
                cancellationToken: leaving);

            if (leaving.IsCancellationRequested)
            {
                await connected.DisposeAsync();
                return;
            }

            call = connected;

            // The video was switched while the call was on its way.
            if (VideoOn != askedVideo)
            {
                await SendVideo(connected);
            }
            var speaker = await playback.OpenCall(PcmAudio.SampleRate, leaving);

            if (leaving.IsCancellationRequested)
            {
                await speaker.DisposeAsync();
                return;
            }

            audio = speaker;
            speaker.Drained += Drained;
            reading = Read(connected, leaving);
        }
        catch (OperationCanceledException hungUp) when (leaving.IsCancellationRequested)
        {
            logger.LogDebug(hungUp, "The call was hung up while it was connecting");
        }
        catch (Exception failure) when (Failures.IsReportable(failure) || failure is DeviceCallFailedException)
        {
            logger.LogWarning("The call could not be started ({Reason})", failure.GetType().Name);
            await Release();
            NeedsModel = !voice.HasLive;
            Refuse(VoiceWords.Sentence(failure));
        }
    }

    public void ToggleMute()
    {
        muted = !muted;
        Changed();
    }

    /// <summary>
    /// Switches between a voice call and a video call without hanging up. The server opens or closes the bot's live
    /// face; the voice goes on throughout, and the bot's picture stands in until the video's first frame.
    /// </summary>
    public async Task ToggleVideo()
    {
        if (!InCall || !OffersVideo)
        {
            return;
        }

        VideoOn = !VideoOn;
        faceMissedVoice = false;
        ResetAvatarVideo();
        (AvatarFrame, AvatarNote) = (null, null);
        Changed();

        // Still connecting, the switch is sent once the call is open.
        if (call is { } connected)
        {
            await SendVideo(connected);
        }
    }

    public void ToggleWords()
    {
        WordsShown = !WordsShown;
        Changed();
    }

    public void ToggleShrunk()
    {
        Shrunk = !Shrunk;
        Changed();
    }

    /// <summary>Ends the call. The server is told, and given a moment to say it is over.</summary>
    public async Task HangUp()
    {
        if (!InCall)
        {
            return;
        }

        // Still connecting: whatever step is on its way is told to stop, what is already held is let go, and the
        // step lets go of its own result when it arrives.
        if (state is CallState.Connecting || call is not { } connected)
        {
            await Release();
            Show(CallState.None);
            return;
        }

        live = false;

        try
        {
            await connected.HangUp();
            await reading.WaitAsync(goodbyeWait, time);
        }
        catch (Exception gone) when (gone is TimeoutException or WebSocketException or IOException or ObjectDisposedException or OperationCanceledException)
        {
            logger.LogInformation("The call was closed without the server's goodbye ({Reason})", gone.GetType().Name);
        }

        await End(null);
    }

    /// <summary>Takes away the surface of a call that is over, or of one that did not start.</summary>
    public void Close()
    {
        if (state is CallState.Ended or CallState.NotStarted)
        {
            Show(CallState.None);
        }
    }

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync()
    {
        voice.Changed -= OptionsChanged;
        await HangUp();
        await Release();
        state = CallState.None;
    }

    #endregion

    #region Events

    /// <summary>Refresh the surrounding conversation. Only the call surface needs pictures, words and clock ticks.</summary>
    public event Action? WorkspaceChanged;

    #endregion

    #region The Call's Events

    private async Task Read(VoiceCall connected, CancellationToken cancellationToken)
    {
        try
        {
            await foreach (var happened in connected.Read(cancellationToken))
            {
                if (!ReferenceEquals(call, connected))
                {
                    return;
                }

                await Handle(connected, happened, cancellationToken);
            }
        }
        catch (OperationCanceledException letGo) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug(letGo, "The call was let go from this side");
        }
    }

    private Task Handle(VoiceCall connected, VoiceCallEvent happened, CancellationToken cancellationToken)
    {
        switch (happened)
        {
            case VoiceCallReady ready:
                return StartListening(connected, ready, cancellationToken);
            case VoiceCallPersonStarted:
                Problem = null;
                return PersonStarted(connected);
            case VoiceCallPersonSaid said:
                Problem = null;
                PersonWords = said.Text;
                droppingAnswer = false;
                Show(answering ? state : CallState.Thinking);
                break;
            case VoiceCallBotSaying saying when !droppingAnswer:
                var clearedProblem = Problem is not null;
                Problem = null;
                BeginAnswer();
                botWordsBuilder.Append(saying.Text);
                BotWords = botWordsBuilder.ToString();
                if (state is not CallState.Speaking || clearedProblem)
                {
                    Show(CallState.Speaking);
                }
                else
                {
                    OnPropertyChanged(nameof(BotWords));
                }

                break;
            case VoiceCallAudio sound:
                ReceiveAudio(sound.Samples);
                break;
            case VoiceCallBotSaid said:
                if (!droppingAnswer && said.Text.Length > 0)
                {
                    Problem = null;
                }

                BotSaid(said.Text);
                break;
            case VoiceCallAvatarFrame frame when VideoOn:
                ReceiveAvatarFrame(frame);
                break;
            case VoiceCallAvatarStalled when VideoOn:
                AvatarStalled();
                break;
            case VoiceCallAvatarUnavailable when VideoOn:
                // The video is off now, so the camera button can ask for it again.
                ResetAvatarVideo();
                (VideoOn, AvatarFrame, AvatarNote) = (false, null, VoiceWords.AvatarUnavailable);
                Changed();
                break;
            case VoiceCallFailed failed:
                Problem = failed.Message;
                Changed();
                break;
            case VoiceCallEnded ended:
                return End(ended.Reason);
        }

        return Task.CompletedTask;
    }

    private async Task StartListening(VoiceCall connected, VoiceCallReady ready, CancellationToken cancellationToken)
    {
        if (microphone is not null)
        {
            return;
        }

        IAsyncDisposable listening;
        try
        {
            listening = await capture.Listen(Heard, cancellationToken);
        }
        catch (Exception failure) when (failure is AudioCaptureException or DeviceCallFailedException || Failures.IsReportable(failure))
        {
            logger.LogWarning("The call microphone could not be started ({Reason})", failure.GetType().Name);
            if (ReferenceEquals(call, connected))
            {
                await Release();
                Refuse(failure is AudioCaptureException refused
                    ? VoiceWords.CaptureFailed(refused, capture.Head)
                    : VoiceWords.Sentence(failure));
            }

            return;
        }

        if (!ReferenceEquals(call, connected) || cancellationToken.IsCancellationRequested)
        {
            await listening.DisposeAsync();
            return;
        }

        microphone = listening;
        var sent = outgoing = Channel.CreateBounded<ReadOnlyMemory<byte>>(new BoundedChannelOptions(MostFramesWaiting)
        {
            FullMode = BoundedChannelFullMode.DropOldest,
            SingleReader = true,
        });
        live = true;
        sending = Send(connected, sent.Reader, cancellationToken);
        maxMinutes = ready.MaxMinutes;
        connectedAt = time.GetTimestamp();
        clock = time.CreateTimer(_ => ui.Post(Tick), null, TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(1));
        elapsed = VoiceWords.Clock(TimeSpan.Zero);
        Show(CallState.Listening);
    }

    private void ReceiveAudio(ReadOnlyMemory<byte> samples)
    {
        audioFrameOrdinal++;
        if (droppingAnswer || audio is not { } speaker)
        {
            return;
        }

        var clearedProblem = Problem is not null;
        Problem = null;
        var startsAt = PcmAudio.Milliseconds(queuedAudioBytes);
        BeginAnswer();
        if (nextAudioStartsAnswer)
        {
            RememberAvatarAnswer(audioFrameOrdinal, startsAt);
            currentAnswerStart = startsAt;
            nextAudioStartsAnswer = false;
            ResetAvatarAnswerRecovery();
            if (!speaker.IsPlaying)
            {
                avatarPlayback = null;
                avatarLeadSince = null;
            }

            HoldVoiceForFace(speaker, audioFrameOrdinal);
        }

        queuedAudioBytes += samples.Length;
        if (heldAnswer is not null)
        {
            heldVoice.Add(samples);
        }
        else
        {
            GuardIfStarting(speaker);
            speaker.Queue(samples);
        }

        if (state is not CallState.Speaking || clearedProblem)
        {
            Show(CallState.Speaking);
        }
    }

    // The person talked over the bot: its voice stops at once, and the server is told how much of the answer was
    // heard, so the model remembers only what was said aloud.
    private async Task PersonStarted(VoiceCall connected)
    {
        nextAudioStartsAnswer = true;
        DropHeldVoice();
        ResetAvatarVideo();
        if (answering && audio is { } speaker)
        {
            var heard = Math.Max(0, speaker.PlayedMilliseconds - answerStartedAt);
            speaker.Flush();
            queuedAudioBytes = BytesAt(speaker.PlayedMilliseconds);
            currentAnswerStart = null;
            avatarAnswerStarts.Clear();
            avatarAnswerOrder.Clear();
            (answering, answerWhole, droppingAnswer) = (false, false, true);
            Show(CallState.Listening);
            await connected.Interrupt(heard);
            return;
        }

        Show(CallState.Listening);
    }

    private void BeginAnswer()
    {
        if (answering)
        {
            return;
        }

        (answering, answerWhole) = (true, false);
        answerStartedAt = audio?.PlayedMilliseconds ?? 0;
        botWordsBuilder.Clear();
        BotWords = string.Empty;
    }

    private void RememberAvatarAnswer(long answer, int startsAt)
    {
        avatarAnswerStarts[answer] = startsAt;
        avatarAnswerOrder.Add(answer);
        if (avatarAnswerOrder.Count <= MostAvatarAnswersRemembered)
        {
            return;
        }

        avatarAnswerStarts.Remove(avatarAnswerOrder[0]);
        avatarAnswerOrder.RemoveAt(0);
    }

    private static long BytesAt(int milliseconds) =>
        (long)milliseconds * PcmAudio.SampleRate * PcmAudio.BytesPerSample / 1000;

    private void BotSaid(string text)
    {
        droppingAnswer = false;
        nextAudioStartsAnswer = true;

        if (text.Length > 0)
        {
            botWordsBuilder.Clear();
            botWordsBuilder.Append(text);
            BotWords = text;
        }

        if (answering)
        {
            answerWhole = true;

            if (audio is not { IsPlaying: true } && heldAnswer is null)
            {
                answering = false;
                Show(CallState.Listening);
                return;
            }
        }

        Changed();
    }

    // The loudspeaker has played all it was given. The bot has finished only if its whole answer had arrived.
    private void Drained() => ui.Post(() =>
    {
        ShowReadyAvatarFrame();
        if (answering && answerWhole && heldAnswer is null && state is CallState.Speaking)
        {
            answering = false;
            Show(CallState.Listening);
        }
    });

    #endregion

    #region The Microphone

    // Called on the device's own thread for each piece the microphone hears.
    private void Heard(ReadOnlyMemory<byte> samples)
    {
        if (!live || muted || Guarded())
        {
            return;
        }

        // The device may reuse its buffer once this returns, so the piece is copied before it waits to be sent.
        outgoing?.Writer.TryWrite(samples.ToArray());
    }

    private async Task Send(VoiceCall connected, ChannelReader<ReadOnlyMemory<byte>> waiting, CancellationToken cancellationToken)
    {
        try
        {
            await foreach (var samples in waiting.ReadAllAsync(cancellationToken))
            {
                await connected.SendAudio(samples, cancellationToken);
            }
        }
        catch (Exception gone) when (gone is OperationCanceledException or WebSocketException or IOException or ObjectDisposedException)
        {
            // The reader of the call's events says that it is over.
            logger.LogDebug("The microphone stopped being sent ({Reason})", gone.GetType().Name);
        }
    }

    // Where the device does not take its own loudspeaker out of the microphone, the first moment of the bot's
    // voice would be heard as the person speaking. The microphone is ignored for that moment.
    private void GuardIfStarting(IAudioOutput speaker)
    {
        if (!capture.CancelsEcho && !speaker.IsPlaying)
        {
            Interlocked.Exchange(ref guardedFrom, time.GetTimestamp());
        }
    }

    private bool Guarded()
    {
        var from = Interlocked.Read(ref guardedFrom);
        return from != 0 && time.GetElapsedTime(from) < EchoGuard;
    }

    #endregion

    #region Private Methods

    private async Task End(string? reason)
    {
        if (!InCall)
        {
            return;
        }

        var limit = maxMinutes;
        await Release();
        Problem = reason switch
        {
            null or VoiceCallEndReasons.HungUp => Problem,
            VoiceCallEndReasons.TimeLimit => VoiceWords.TimeLimitReached(limit),
            VoiceCallEndReasons.Provider => Problem ?? VoiceWords.ProviderEndedCall,
            _ => Problem ?? VoiceWords.CallDisconnected,
        };
        Show(CallState.Ended);
    }

    private void Refuse(string why)
    {
        Problem = why;
        Show(CallState.NotStarted);
    }

    // Lets go of the microphone, the loudspeaker and the socket, in that order, so nothing is heard or played after.
    private async Task Release()
    {
        live = false;
        faceMissedVoice = false;
        DropHeldVoice();
        ResetAvatarVideo();
        AvatarFrame = null;
        AvatarNote = null;
        clock?.Dispose();
        clock = null;
        audioFrameOrdinal = 0;
        queuedAudioBytes = 0;
        nextAudioStartsAnswer = true;
        currentAnswerStart = null;
        avatarAnswerStarts.Clear();
        avatarAnswerOrder.Clear();
        Interlocked.Exchange(ref guardedFrom, 0);
        var (connected, listening, speaker, asked) = (call, microphone, audio, calling);
        (call, microphone, audio, calling) = (null, null, null, null);
        outgoing?.Writer.TryComplete();
        outgoing = null;

        if (listening is not null)
        {
            await listening.DisposeAsync();
        }

        if (speaker is not null)
        {
            speaker.Drained -= Drained;
            speaker.Flush();
            await speaker.DisposeAsync();
        }

        await (asked?.CancelAsync() ?? Task.CompletedTask);

        if (connected is not null)
        {
            await connected.DisposeAsync();
        }

        asked?.Dispose();
    }

    private async Task SendVideo(VoiceCall connected)
    {
        try
        {
            await connected.ShowVideo(VideoOn, calling?.Token ?? CancellationToken.None);
        }
        catch (Exception gone) when (gone is WebSocketException or IOException or ObjectDisposedException or OperationCanceledException)
        {
            // The reader of the call's events says that it is over.
            logger.LogDebug("The video switch was not sent ({Reason})", gone.GetType().Name);
        }
    }

    // A live face that is showing takes a moment to start saying an answer. The answer's sound waits for the face's
    // first picture of it, or for FaceWait. Sound that follows sound still playing goes on with no wait: the face is
    // already in step with it.
    private void HoldVoiceForFace(IAudioOutput speaker, long answer)
    {
        if (heldAnswer is not null || faceMissedVoice || !VideoOn || AvatarFrame is null || speaker.IsPlaying
            || time.GetElapsedTime(lastAvatarFrameAt) >= avatarFrameWindow)
        {
            return;
        }

        heldAnswer = answer;
        faceWaitClock = time.CreateTimer(
            _ => ui.Post(() =>
            {
                if (heldAnswer == answer)
                {
                    faceMissedVoice = true;
                    PlayHeldVoice();
                }
            }),
            null,
            FaceWait,
            Timeout.InfiniteTimeSpan);
    }

    private void PlayHeldVoice()
    {
        if (heldAnswer is null)
        {
            return;
        }

        StopHoldingVoice();
        if (audio is { } speaker && heldVoice.Count > 0)
        {
            GuardIfStarting(speaker);
            foreach (var samples in heldVoice)
            {
                speaker.Queue(samples);
            }
        }

        heldVoice.Clear();
    }

    // The sound kept for the face is not played at all: the person talked over it, or the call is over.
    private void DropHeldVoice()
    {
        StopHoldingVoice();
        heldVoice.Clear();
    }

    private void StopHoldingVoice()
    {
        heldAnswer = null;
        faceWaitClock?.Dispose();
        faceWaitClock = null;
    }

    private void ReceiveAvatarFrame(VoiceCallAvatarFrame frame)
    {
        var now = time.GetTimestamp();
        if (frame.AudioMs is not null)
        {
            faceMissedVoice = false;
            // A picture of an earlier answer is the face still finishing that one. Any other is the face on this one.
            if (heldAnswer is { } held
                && (frame.Answer is not { } saying || saying >= held || !avatarAnswerStarts.ContainsKey(saying)))
            {
                PlayHeldVoice();
            }
        }

        if (frame.AudioMs is not { } audioMs)
        {
            unexpectedAvatarAnswer = null;
            avatarLeadSince = null;
            ShowAvatarFrameWithoutWaiting(frame.Jpeg, now);
            return;
        }

        if (droppingAnswer)
        {
            return;
        }

        if (AvatarAnswerStart(frame.Answer, now) is not { } startsAt)
        {
            if (frame.Answer is null)
            {
                ShowAvatarFrameWithoutWaiting(frame.Jpeg, now);
            }

            return;
        }

        if (audio is not { } speaker)
        {
            ShowAvatarFrameWithoutWaiting(frame.Jpeg, now);
            return;
        }

        var dueAt = startsAt + (long)Math.Max(0, audioMs);
        var played = speaker.PlayedMilliseconds;
        if (currentAnswerStart is { } current && dueAt < current && played >= current)
        {
            return;
        }

        unexpectedAvatarAnswer = null;
        if (!CanTimeAvatarFrame(dueAt, played, now) && dueAt > played)
        {
            ShowAvatarFrameWithoutWaiting(frame.Jpeg, now);
            return;
        }

        lastAvatarFrameAt = now;
        if (dueAt <= played)
        {
            RemoveWaitingFramesDueBy(played);
            ShowAvatarFrame(frame.Jpeg);
            StopAvatarFrameClockIfIdle();
            return;
        }

        InsertWaitingAvatarFrame(new(frame.Jpeg, dueAt, now));
        PruneWaitingAvatarFrames();
        avatarFrameClock ??= time.CreateTimer(
            _ =>
            {
                if (Interlocked.Exchange(ref avatarTickQueued, 1) == 0)
                {
                    ui.Post(ShowReadyAvatarFrame);
                }
            },
            null,
            avatarFrameTick,
            avatarFrameTick);
    }

    private int? AvatarAnswerStart(long? answer, long now)
    {
        if (answer is not { } ordinal)
        {
            return currentAnswerStart;
        }

        if (avatarAnswerStarts.TryGetValue(ordinal, out var knownStart))
        {
            return knownStart;
        }

        if (ordinal == avatarAnswerAlias)
        {
            return currentAnswerStart;
        }

        if (currentAnswerStart is not { } startsAt)
        {
            return null;
        }

        // A consistently repeated ordinal can be a discarded binary chunk from the preceding interruption.
        if (unexpectedAvatarAnswer is not { } pending || pending.Ordinal != ordinal
            || time.GetElapsedTime(pending.LastSeen, now) >= avatarStall)
        {
            unexpectedAvatarAnswer = new(ordinal, now, now);
            return null;
        }

        if (time.GetElapsedTime(pending.Since, now) <= avatarFrameWindow)
        {
            unexpectedAvatarAnswer = pending with { LastSeen = now };
            return null;
        }

        avatarAnswerAlias = ordinal;
        unexpectedAvatarAnswer = null;
        return startsAt;
    }

    private bool CanTimeAvatarFrame(long dueAt, int played, long now)
    {
        ObserveAvatarPlayback(played, now);
        avatarLeadSince = dueAt - played > avatarFrameWindow.TotalMilliseconds ? avatarLeadSince ?? now : null;
        return avatarPlayback is { } progress && time.GetElapsedTime(progress.Since, now) < avatarPlaybackTimeout
            && (avatarLeadSince is not { } lead || time.GetElapsedTime(lead, now) < avatarPlaybackTimeout);
    }

    private void ObserveAvatarPlayback(int played, long now)
    {
        if (avatarPlayback is not { } sample || played > sample.Played)
        {
            avatarPlayback = new(played, now);
        }
    }

    private void ShowAvatarFrameWithoutWaiting(byte[] jpeg, long receivedAt)
    {
        lastAvatarFrameAt = receivedAt;
        ClearWaitingAvatarFrames();
        ShowAvatarFrame(jpeg);
    }

    private void ShowAvatarFrame(byte[] jpeg)
    {
        AvatarFrame = jpeg;
        if (AvatarNote is null)
        {
            OnPropertyChanged(nameof(AvatarFrame));
            return;
        }

        AvatarNote = null;
        Changed();
    }

    private void ShowReadyAvatarFrame()
    {
        Volatile.Write(ref avatarTickQueued, 0);
        PruneWaitingAvatarFrames();
        if (audio is not { } speaker)
        {
            if (waitingAvatarFrames.Count > 0)
            {
                var latest = waitingAvatarFrames[^1];
                ClearWaitingAvatarFrames();
                ShowAvatarFrame(latest.Jpeg);
            }

            return;
        }

        var played = speaker.PlayedMilliseconds;
        if (waitingAvatarFrames.Count > 0)
        {
            ObserveAvatarPlayback(played, time.GetTimestamp());
        }

        var eligible = -1;
        for (var index = waitingAvatarFrames.Count - 1; index >= 0; index--)
        {
            if (waitingAvatarFrames[index].DueAt <= played)
            {
                eligible = index;
                break;
            }
        }

        if (eligible >= 0)
        {
            var latest = waitingAvatarFrames[eligible];
            waitingAvatarFrames.RemoveRange(0, eligible + 1);
            ShowAvatarFrame(latest.Jpeg);
        }

        StopAvatarFrameClockIfIdle();
    }

    private void InsertWaitingAvatarFrame(WaitingAvatarFrame frame)
    {
        var count = waitingAvatarFrames.Count;
        if (count == 0 || waitingAvatarFrames[count - 1].DueAt <= frame.DueAt)
        {
            waitingAvatarFrames.Add(frame);
            return;
        }

        var index = count - 1;
        while (index > 0 && waitingAvatarFrames[index - 1].DueAt > frame.DueAt)
        {
            index--;
        }

        waitingAvatarFrames.Insert(index, frame);
    }

    private void RemoveWaitingFramesDueBy(int played)
    {
        var removeCount = 0;
        while (removeCount < waitingAvatarFrames.Count && waitingAvatarFrames[removeCount].DueAt <= played)
        {
            removeCount++;
        }

        if (removeCount > 0)
        {
            waitingAvatarFrames.RemoveRange(0, removeCount);
        }
    }

    private void PruneWaitingAvatarFrames()
    {
        var write = 0;
        var now = time.GetTimestamp();
        for (var read = 0; read < waitingAvatarFrames.Count; read++)
        {
            var candidate = waitingAvatarFrames[read];
            if (time.GetElapsedTime(candidate.ReceivedAt, now) <= avatarFrameWindow)
            {
                waitingAvatarFrames[write++] = candidate;
            }
        }

        if (write < waitingAvatarFrames.Count)
        {
            waitingAvatarFrames.RemoveRange(write, waitingAvatarFrames.Count - write);
        }

        var drop = 0;
        var count = waitingAvatarFrames.Count;
        if (count > MostAvatarFramesWaiting)
        {
            drop = count - MostAvatarFramesWaiting;
        }

        if (count - drop >= 2)
        {
            var latestDue = waitingAvatarFrames[count - 1].DueAt;
            var windowMs = avatarFrameWindow.TotalMilliseconds;
            while (count - drop >= 2 && latestDue - waitingAvatarFrames[drop].DueAt > windowMs)
            {
                drop++;
            }
        }

        if (drop > 0)
        {
            waitingAvatarFrames.RemoveRange(0, drop);
        }

        StopAvatarFrameClockIfIdle();
    }

    private void AvatarStalled()
    {
        ResetAvatarVideo();
        (AvatarFrame, AvatarNote) = (null, VoiceWords.AvatarUnavailable);
        Changed();
    }

    private void ResetAvatarVideo()
    {
        // With no face to wait for, sound kept for it is played.
        PlayHeldVoice();
        ClearWaitingAvatarFrames();
        avatarPlayback = null;
        avatarLeadSince = null;
        ResetAvatarAnswerRecovery();
    }

    private void ResetAvatarAnswerRecovery()
    {
        unexpectedAvatarAnswer = null;
        avatarAnswerAlias = null;
    }

    private void ClearWaitingAvatarFrames()
    {
        waitingAvatarFrames.Clear();
        Volatile.Write(ref avatarTickQueued, 0);
        avatarFrameClock?.Dispose();
        avatarFrameClock = null;
    }

    private void StopAvatarFrameClockIfIdle()
    {
        if (waitingAvatarFrames.Count > 0)
        {
            return;
        }

        avatarFrameClock?.Dispose();
        avatarFrameClock = null;
    }

    private void Tick()
    {
        if (clock is null)
        {
            return;
        }

        elapsed = VoiceWords.Clock(time.GetElapsedTime(connectedAt));
        if (AvatarFrame is not null && time.GetElapsedTime(lastAvatarFrameAt) >= avatarStall)
        {
            AvatarStalled();
            return;
        }

        OnPropertyChanged(nameof(Elapsed));
    }

    private void Show(CallState next)
    {
        state = next;
        Changed();
    }

    private void Changed()
    {
        OnPropertyChanged(string.Empty);
        WorkspaceChanged?.Invoke();
    }

    private void OptionsChanged() => ui.Post(Changed);

    #endregion

    #region Nested Types

    private readonly record struct AvatarPlaybackProgress(int Played, long Since);

    private readonly record struct UnexpectedAvatarAnswer(long Ordinal, long Since, long LastSeen);

    private sealed record WaitingAvatarFrame(byte[] Jpeg, long DueAt, long ReceivedAt);

    #endregion
}
