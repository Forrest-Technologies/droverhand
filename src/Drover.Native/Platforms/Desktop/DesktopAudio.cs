namespace Drover.Native.Platform;

/// <summary>
/// The microphone and the loudspeaker of a desktop, on Windows, macOS and Linux, through the system's own sound
/// service (SoundFlow over miniaudio). The device is opened at the rate asked for and the system converts to and from
/// its own, so what crosses here is always 16-bit samples of one channel. A message is recorded as those samples and
/// handed over as a WAV file (<see cref="PcmRecording"/>). A desktop has no echo cancellation here, so a call ignores the microphone for a moment
/// after the bot starts to speak; headphones keep the bot's voice out of the microphone for the rest. Sound is held in
/// memory only.
/// </summary>
internal sealed class DesktopAudio(ILogger<DesktopAudio> logger, IReadOnlyList<MiniAudioBackend>? backends = null)
    : IAudioCapture, IAudioPlayback, IDisposable
{
    #region Private Fields

    // Coalesce tiny native capture callbacks into ~20 ms chunks (480 samples = 960 bytes at 24 kHz) so upstream
    // WebSockets are not flooded with 100+ tiny packets per second.
    private const int CaptureChunkBytes = PcmAudio.SampleRate * PcmAudio.BytesPerSample / 50;

    private readonly Lock opening = new();

    private MiniAudioEngine? engine;

    #endregion

    #region Constructors

    public DesktopAudio(ILogger<DesktopAudio> logger)
        : this(logger, null)
    {
    }

    #endregion

    #region Properties

    public bool IsAvailable => true;

    public bool CancelsEcho => false;

    public AudioHead Head => AudioHead.Desktop;

    #endregion

    #region Interface Implementations

    public Task<IAudioRecording> Record(CancellationToken cancellationToken = default) => PcmRecording.Start(Listen, cancellationToken);

    public Task<IAsyncDisposable> Listen(Action<ReadOnlyMemory<byte>> heard, CancellationToken cancellationToken = default) =>
        Task.FromResult<IAsyncDisposable>(Capture(heard));

    public Task<IAudioOutput> Open(int sampleRate, CancellationToken cancellationToken = default)
    {
        try
        {
            var sound = Engine();
            var format = Format(sampleRate);
            var device = sound.InitializePlaybackDevice(null, format);
            var output = new Output(sound, format, device);
            device.MasterMixer.AddComponent(output);
            device.Start();
            return Task.FromResult<IAudioOutput>(output);
        }
        catch (Exception failure) when (IsDeviceFailure(failure))
        {
            logger.LogWarning(failure, "The sound output could not be opened");
            throw new DeviceCallFailedException("The system could not open its sound output.", failure);
        }
    }

    public void Dispose() => engine?.Dispose();

    #endregion

    #region Private Methods

    private static AudioFormat Format(int sampleRate) =>
        new() { Format = SampleFormat.F32, Channels = PcmAudio.Channels, Layout = ChannelLayout.Mono, SampleRate = sampleRate };

    // The engine is made at the first use, so an app that never records or plays loads no sound library at all.
    private MiniAudioEngine Engine()
    {
        lock (opening)
        {
            return engine ??= new MiniAudioEngine(backends);
        }
    }

    // Opens the default microphone and hands over what it hears as 16-bit samples, on the system's sound thread.
    private Listening Capture(Action<ReadOnlyMemory<byte>> heard)
    {
        try
        {
            var sound = Engine();
            sound.UpdateAudioDevicesInfo();

            if (sound.CaptureDevices.Length == 0)
            {
                throw new AudioCaptureException(AudioCaptureFailure.NoMicrophone);
            }

            var device = sound.InitializeCaptureDevice(null, Format(PcmAudio.SampleRate));
            var listening = new Listening(device, heard);
            listening.Start();
            return listening;
        }
        catch (Exception failure) when (IsDeviceFailure(failure))
        {
            logger.LogWarning(failure, "The microphone could not be opened");
            throw new AudioCaptureException(Refused(failure) ? AudioCaptureFailure.PermissionRefused : AudioCaptureFailure.Failed, failure);
        }
    }

    private static bool IsDeviceFailure(Exception failure) =>
        failure is BackendException or DllNotFoundException or EntryPointNotFoundException or InvalidOperationException or BadImageFormatException;

    // The system said no, which is what a privacy setting that keeps the microphone from the app answers.
    private static bool Refused(Exception failure) =>
        failure is BackendException && failure.Message.Contains("access", StringComparison.OrdinalIgnoreCase);

    #endregion

    #region Nested Types

    private sealed class Listening(AudioCaptureDevice device, Action<ReadOnlyMemory<byte>> heard) : IAsyncDisposable
    {
        #region Private Fields

        private readonly Lock buffering = new();

        private byte[] scratch = new byte[CaptureChunkBytes];

        private int filled;

        private bool stopped;

        #endregion

        #region Public Methods

        public void Start()
        {
            device.OnAudioProcessed += (samples, _) => Take(samples);
            device.Start();
        }

        public void Take(ReadOnlySpan<float> samples)
        {
            if (samples.IsEmpty)
            {
                return;
            }

            lock (buffering)
            {
                if (stopped)
                {
                    return;
                }

                var incomingBytes = samples.Length * PcmAudio.BytesPerSample;
                var required = filled + incomingBytes;
                if (required > scratch.Length)
                {
                    Array.Resize(ref scratch, Math.Max(required, scratch.Length * 2));
                }

                ConvertFloatToPcm16(samples, scratch.AsSpan(filled, incomingBytes));
                filled = required;

                if (filled >= CaptureChunkBytes)
                {
                    heard(scratch.AsMemory(0, filled));
                    filled = 0;
                }
            }
        }

        #endregion

        #region Interface Implementations

        public ValueTask DisposeAsync()
        {
            device.Stop();
            lock (buffering)
            {
                stopped = true;
                if (filled > 0)
                {
                    heard(scratch.AsMemory(0, filled));
                    filled = 0;
                }
            }

            device.Dispose();
            return ValueTask.CompletedTask;
        }

        #endregion

        #region Private Methods

        private static void ConvertFloatToPcm16(ReadOnlySpan<float> samples, Span<byte> destination)
        {
            if (BitConverter.IsLittleEndian)
            {
                var target = MemoryMarshal.Cast<byte, short>(destination);
                for (var index = 0; index < samples.Length; index++)
                {
                    var sample = Math.Clamp(samples[index], -1f, 1f);
                    target[index] = (short)(sample * short.MaxValue);
                }

                return;
            }

            for (var index = 0; index < samples.Length; index++)
            {
                var sample = Math.Clamp(samples[index], -1f, 1f);
                BinaryPrimitives.WriteInt16LittleEndian(
                    destination[(index * PcmAudio.BytesPerSample)..], (short)(sample * short.MaxValue));
            }
        }

        #endregion
    }

    // What is to be played, as a part of the system's sound graph: the system asks it for the next samples on its
    // own thread, and gets silence while nothing is queued. Uses a reusable ring buffer to avoid per-chunk allocations.
    private sealed class Output(AudioEngine sound, AudioFormat format, AudioPlaybackDevice device) : SoundComponent(sound, format), IAudioOutput
    {
        #region Private Fields

        private const float SampleScale = 1f / short.MaxValue;

        private readonly Lock queueing = new();

        private float[] ring = new float[format.SampleRate * 4];

        private int readIndex;

        private int writeIndex;

        private int buffered;

        private long playedFrames;

        private bool playing;

        #endregion

        #region Properties

        public override string Name { get; set; } = "DroverHand voice";

        public int PlayedMilliseconds => (int)(Interlocked.Read(ref playedFrames) * 1000 / Format.SampleRate);

        public bool IsPlaying
        {
            get
            {
                lock (queueing)
                {
                    return playing;
                }
            }
        }

        public event Action? Drained;

        #endregion

        #region Interface Implementations

        public void Queue(ReadOnlyMemory<byte> samples)
        {
            var count = samples.Length / PcmAudio.BytesPerSample;
            if (count <= 0)
            {
                return;
            }

            var span = samples.Span;
            lock (queueing)
            {
                EnsureCapacity(buffered + count);
                var first = Math.Min(count, ring.Length - writeIndex);
                ConvertPcm16ToFloat(span[..(first * PcmAudio.BytesPerSample)], ring.AsSpan(writeIndex, first));
                if (first < count)
                {
                    ConvertPcm16ToFloat(
                        span.Slice(first * PcmAudio.BytesPerSample, (count - first) * PcmAudio.BytesPerSample),
                        ring.AsSpan(0, count - first));
                }

                writeIndex = (writeIndex + count) % ring.Length;
                buffered += count;
                playing = true;
            }
        }

        public void Flush()
        {
            lock (queueing)
            {
                readIndex = 0;
                writeIndex = 0;
                buffered = 0;
                playing = false;
            }
        }

        public ValueTask DisposeAsync()
        {
            Flush();
            device.Stop();
            device.MasterMixer.RemoveComponent(this);
            Dispose();
            device.Dispose();
            return ValueTask.CompletedTask;
        }

        #endregion

        #region Private Methods

        protected override void GenerateAudio(Span<float> buffer, int channels)
        {
            var drained = false;

            lock (queueing)
            {
                var frames = buffer.Length / channels;
                var taken = Math.Min(frames, buffered);

                if (taken > 0)
                {
                    var first = Math.Min(taken, ring.Length - readIndex);
                    if (channels == 1)
                    {
                        ring.AsSpan(readIndex, first).CopyTo(buffer[..first]);
                        if (first < taken)
                        {
                            ring.AsSpan(0, taken - first).CopyTo(buffer.Slice(first, taken - first));
                        }
                    }
                    else
                    {
                        FillChannels(ring.AsSpan(readIndex, first), buffer, 0, channels);
                        if (first < taken)
                        {
                            FillChannels(ring.AsSpan(0, taken - first), buffer, first, channels);
                        }
                    }

                    readIndex = (readIndex + taken) % ring.Length;
                    buffered -= taken;
                    Interlocked.Add(ref playedFrames, taken);
                }

                if (taken < frames)
                {
                    buffer[(taken * channels)..].Clear();
                }

                if (playing && buffered == 0)
                {
                    playing = false;
                    drained = true;
                }
            }

            if (drained)
            {
                Drained?.Invoke();
            }
        }

        private void EnsureCapacity(int required)
        {
            if (required <= ring.Length)
            {
                return;
            }

            var nextCapacity = ring.Length;
            while (nextCapacity < required)
            {
                nextCapacity *= 2;
            }

            var nextRing = new float[nextCapacity];
            if (buffered > 0)
            {
                var first = Math.Min(buffered, ring.Length - readIndex);
                ring.AsSpan(readIndex, first).CopyTo(nextRing);
                if (first < buffered)
                {
                    ring.AsSpan(0, buffered - first).CopyTo(nextRing.AsSpan(first));
                }
            }

            ring = nextRing;
            readIndex = 0;
            writeIndex = buffered;
        }

        private static void ConvertPcm16ToFloat(ReadOnlySpan<byte> source, Span<float> destination)
        {
            if (BitConverter.IsLittleEndian)
            {
                var samples = MemoryMarshal.Cast<byte, short>(source);
                for (var index = 0; index < destination.Length; index++)
                {
                    destination[index] = samples[index] * SampleScale;
                }

                return;
            }

            for (var index = 0; index < destination.Length; index++)
            {
                destination[index] = BinaryPrimitives.ReadInt16LittleEndian(source[(index * PcmAudio.BytesPerSample)..]) * SampleScale;
            }
        }

        private static void FillChannels(ReadOnlySpan<float> source, Span<float> destination, int frameOffset, int channels)
        {
            for (var index = 0; index < source.Length; index++)
            {
                destination.Slice((frameOffset + index) * channels, channels).Fill(source[index]);
            }
        }

        #endregion
    }

    #endregion
}
