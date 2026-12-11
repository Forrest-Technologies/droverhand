namespace Drover.Native.Platform;

/// <summary>
/// One audio graph for both sides of a conversation so Apple's voice processing has the speaker reference.
/// A call reserves its output first. Only the server's ready event starts the microphone.
/// </summary>
internal sealed class IosAudio(ILogger<IosAudio> logger) : IAudioCapture, IAudioPlayback, IDisposable
{
    #region Private Fields

    private readonly Lock gate = new();

    private Session? current;

    #endregion

    #region Properties

    public bool IsAvailable => true;

    public bool CancelsEcho => true;

    public AudioHead Head => AudioHead.Apple;

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        lock (gate)
        {
            if (current is { } session)
            {
                Release(session);
            }
        }
    }

    public Task<IAudioRecording> Record(CancellationToken cancellationToken = default) =>
        PcmRecording.Start((heard, token) => Capture(heard, false, token), cancellationToken);

    public Task<IAsyncDisposable> Listen(
        Action<ReadOnlyMemory<byte>> heard, CancellationToken cancellationToken = default) =>
        Capture(heard, true, cancellationToken);

    public Task<IAudioOutput> OpenCall(int sampleRate, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        lock (gate)
        {
            var session = Reserve(sampleRate);
            session.WaitingForMicrophone = true;
            return Task.FromResult<IAudioOutput>(session);
        }
    }

    public Task<IAudioOutput> Open(int sampleRate, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        lock (gate)
        {
            var session = Reserve(sampleRate);
            try
            {
                session.Start(null);
                return Task.FromResult<IAudioOutput>(session);
            }
            catch (Exception failure)
            {
                Release(session);
                throw new DeviceCallFailedException("iOS could not open the speaker.", failure);
            }
        }
    }

    #endregion

    #region Private Methods

    private async Task<IAsyncDisposable> Capture(
        Action<ReadOnlyMemory<byte>> heard, bool forCall, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        Session session;
        lock (gate)
        {
            session = forCall && current is { WaitingForMicrophone: true } call ? call : Reserve(PcmAudio.SampleRate);
            session.WaitingForMicrophone = false;
        }

        try
        {
            var granted = await Permission().WaitAsync(cancellationToken);
            lock (gate)
            {
                cancellationToken.ThrowIfCancellationRequested();
                if (!granted)
                {
                    throw new AudioCaptureException(AudioCaptureFailure.PermissionRefused);
                }

                if (session != current)
                {
                    throw new AudioCaptureException(AudioCaptureFailure.Failed);
                }

                session.Start(heard);
                return session;
            }
        }
        catch (Exception failure)
        {
            Release(session);
            if (failure is AudioCaptureException or OperationCanceledException)
            {
                throw;
            }

            logger.LogWarning("iOS microphone startup failed ({Reason})", failure.GetType().Name);
            throw new AudioCaptureException(AudioCaptureFailure.Failed, failure);
        }
    }

    private static Task<bool> Permission()
    {
        if (OperatingSystem.IsIOSVersionAtLeast(17))
        {
            return AVAudioApplication.RequestRecordPermissionAsync();
        }

        var reply = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        AVAudioSession.SharedInstance().RequestRecordPermission(allowed => reply.TrySetResult(allowed));
        return reply.Task;
    }

    private Session Reserve(int rate)
    {
        if (current is not null)
        {
            throw new DeviceCallFailedException("Another recording or playback is still using the audio device.");
        }

        return current = new(this, rate);
    }

    private void Release(Session session)
    {
        lock (gate)
        {
            if (current != session)
            {
                return;
            }

            current = null;
            session.Stop();
        }
    }

    private void Resume(Session session)
    {
        lock (gate)
        {
            if (current == session && !session.Restart())
            {
                logger.LogWarning("iOS could not resume audio after an interruption");
            }
        }
    }

    #endregion

    #region Nested Types

    private sealed class Session(IosAudio owner, int rate) : IAudioOutput
    {
        #region Private Fields

        private readonly IosPlayback playback = new(rate);

        private AVAudioEngine? engine;

        private AVAudioSourceNode? source;

        private IosMicrophone? microphone;

        private Foundation.NSObject? interruptions;

        private Foundation.NSObject? configuration;

        private volatile bool interrupted;

        private bool active;

        #endregion

        #region Properties

        public bool WaitingForMicrophone { get; set; }

        public int PlayedMilliseconds => playback.PlayedMilliseconds;

        public bool IsPlaying => playback.IsPlaying;

        public event Action? Drained;

        #endregion

        #region Public Methods

        public void Start(Action<ReadOnlyMemory<byte>>? heard)
        {
            var audio = AVAudioSession.SharedInstance();
            var recording = heard is not null;
            var category = recording ? AVAudioSessionCategory.PlayAndRecord : AVAudioSessionCategory.Playback;
            var mode = recording ? AVAudioSessionMode.VoiceChat : AVAudioSessionMode.Default;
            var options = recording ? AVAudioSessionCategoryOptions.DefaultToSpeaker : 0;
            if (!audio.SetCategory(category, mode, options, out _) || !audio.SetActive(true, out _))
            {
                throw new DeviceCallFailedException("iOS could not activate the audio session.");
            }

            active = true;
            engine = new();
            if (heard is not null)
            {
                if (!audio.InputAvailable)
                {
                    throw new AudioCaptureException(AudioCaptureFailure.NoMicrophone);
                }

                if (!engine.InputNode.SetVoiceProcessingEnabled(true, out _))
                {
                    throw new AudioCaptureException(AudioCaptureFailure.Failed);
                }

                microphone = new(heard);
                microphone.Start(engine.InputNode);
            }

            source = IosSource.Connect(engine, rate, playback, NotifyDrained);
            engine.Prepare();
            playback.SetLatency(Math.Max(source.OutputPresentationLatency, audio.OutputLatency));
            if (!engine.StartAndReturnError(out _))
            {
                throw new DeviceCallFailedException("iOS could not start sound.");
            }

            interruptions = AVAudioSession.Notifications.ObserveInterruption((_, change) =>
            {
                interrupted = change.InterruptionType == AVAudioSessionInterruptionType.Began;
                if (!interrupted && change.Option.HasFlag(AVAudioSessionInterruptionOptions.ShouldResume))
                {
                    RequestRestart();
                }
            });
            configuration = AVAudioEngine.Notifications.ObserveConfigurationChange(engine, (_, _) => RequestRestart());
        }

        public bool Restart() => engine is not null && (interrupted || engine.Running
            || (AVAudioSession.SharedInstance().SetActive(true, out _) && engine.StartAndReturnError(out _)));

        public void Stop()
        {
            configuration?.Dispose();
            interruptions?.Dispose();
            engine?.Stop();
            microphone?.Dispose();
            engine?.Dispose();
            source?.Dispose();
            playback.Flush();
            if (active)
            {
                AVAudioSession.SharedInstance().SetActive(
                    false, AVAudioSessionSetActiveOptions.NotifyOthersOnDeactivation, out _);
            }
        }

        #endregion

        #region Interface Implementations

        public void Queue(ReadOnlyMemory<byte> samples) => playback.Queue(samples.Span);

        public void Flush() => playback.Flush();

        public ValueTask DisposeAsync()
        {
            owner.Release(this);
            return ValueTask.CompletedTask;
        }

        #endregion

        #region Private Methods

        // Apple delivers configuration changes on an internal audio queue. Restart off that queue.
        private void RequestRestart() => ThreadPool.QueueUserWorkItem(_ => owner.Resume(this));

        private void NotifyDrained()
        {
            if (!playback.IsPlaying)
            {
                Drained?.Invoke();
            }
        }

        #endregion
    }

    #endregion
}
