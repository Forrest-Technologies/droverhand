namespace Drover.Native.Platform;

/// <summary>Keep one sample-rate converter across microphone buffers, including fractional input frames.</summary>
internal sealed class IosMicrophone(Action<ReadOnlyMemory<byte>> heard) : IDisposable
{
    #region Private Fields

    private readonly Lock gate = new();

    private readonly AVAudioFormat target = new(AVAudioCommonFormat.PCMInt16, PcmAudio.SampleRate, 1, false);

    private AVAudioConverter? converter;

    private AVAudioPcmBuffer? converted;

    private AVAudioInputNode? tapped;

    private bool disposed;

    #endregion

    #region Public Methods

    public void Start(AVAudioInputNode input)
    {
        using var format = input.GetBusOutputFormat(0);
        if (format.SampleRate <= 0 || format.ChannelCount == 0)
        {
            throw new AudioCaptureException(AudioCaptureFailure.NoMicrophone);
        }

        var frames = (uint)(format.SampleRate / 50);
        if (OperatingSystem.IsIOSVersionAtLeast(27))
        {
            if (!input.InstallTapOnBus(0, frames, null, out _, (buffer, _) => Capture(buffer)))
            {
                throw new AudioCaptureException(AudioCaptureFailure.Failed);
            }
        }
        else
        {
            input.InstallTapOnBus(0, frames, null, (buffer, _) => Capture(buffer));
        }

        tapped = input;
    }

    public void Capture(AVAudioPcmBuffer buffer)
    {
        lock (gate)
        {
            if (disposed || buffer.FrameLength == 0)
            {
                return;
            }

            var format = buffer.Format;
            if (converter is null || converter.InputFormat != format)
            {
                converter?.Dispose();
                converter = new(format, target);
            }

            var capacity = (uint)Math.Ceiling(buffer.FrameLength * target.SampleRate / format.SampleRate) + 32;
            if (converted is null || converted.FrameCapacity < capacity)
            {
                converted?.Dispose();
                converted = new(target, capacity);
            }

            var supplied = false;
            converted.FrameLength = 0;
            var result = converter.ConvertToBuffer(converted, out _,
                (uint packets, out AVAudioConverterInputStatus status) =>
                {
                    status = supplied ? AVAudioConverterInputStatus.NoDataNow : AVAudioConverterInputStatus.HaveData;
                    if (supplied)
                    {
                        // AVAudioConverter requires nil for NoDataNow despite the binding's annotation.
                        return null!;
                    }

                    supplied = true;
                    return buffer;
                });
            if (result == AVAudioConverterOutputStatus.Error || converted.FrameLength == 0)
            {
                return;
            }

            var bytes = new byte[converted.FrameLength * PcmAudio.BytesPerSample];
            Marshal.Copy(Marshal.ReadIntPtr(converted.Int16ChannelData), bytes, 0, bytes.Length);
            heard(bytes);
        }
    }

    #endregion

    #region Interface Implementations

    public void Dispose()
    {
        tapped?.RemoveTapOnBus(0);
        tapped = null;

        lock (gate)
        {
            disposed = true;
            converter?.Dispose();
            converted?.Dispose();
            target.Dispose();
        }
    }

    #endregion
}
