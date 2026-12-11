#if __IOS__
namespace Drover.Native.Checks;

internal sealed partial class ScreenChecks
{
    // Exercise the real audio callback on the simulator without asking for microphone access or playing a tone.
    private static async Task CheckIosAudio()
    {
        var services = ((App)Application.Current).Services;
        var speaker = services.GetRequiredService<IAudioPlayback>();
        var microphone = services.GetRequiredService<IAudioCapture>();
        if (!speaker.IsAvailable || !microphone.IsAvailable || !ReferenceEquals(speaker, microphone))
        {
            throw new CheckFailedException("the call does not share the iOS microphone and speaker");
        }

        await using (var waiting = await speaker.OpenCall(PcmAudio.SampleRate))
        {
            waiting.Queue(new byte[480]);
            if (!waiting.IsPlaying || waiting.PlayedMilliseconds != 0)
            {
                throw new CheckFailedException("speech advanced while waiting for the first picture");
            }

            waiting.Flush();
        }

        CheckMicrophoneConversion();
        var frames = 480u;
        var playback = new IosPlayback(PcmAudio.SampleRate);
        var drained = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var engine = new AVAudioEngine();
        using var format = new AVAudioFormat(PcmAudio.SampleRate, 1);
        using var node = IosSource.Connect(engine, PcmAudio.SampleRate, playback, () => drained.TrySetResult());
        if (!engine.EnableManualRenderingMode(AVAudioEngineManualRenderingMode.Offline, format, frames, out _)
            || !engine.StartAndReturnError(out _))
        {
            throw new CheckFailedException("the iOS mixer could not start in offline mode");
        }

        using var output = new AVAudioPcmBuffer(format, frames);
        var input = new byte[frames * 2];
        for (var i = 1; i < input.Length; i += 2)
        {
            input[i] = 64;
        }

        playback.Queue(input);
        var rendered = engine.RenderOffline(frames, output, out _);
        if (rendered != AVAudioEngineManualRenderingStatus.Success || output.FrameLength != frames
            || playback.PlayedMilliseconds != 20 || playback.IsPlaying)
        {
            throw new CheckFailedException("the iOS output did not render exactly 20 ms of speech");
        }

        var samples = new float[frames];
        Marshal.Copy(Marshal.ReadIntPtr(output.FloatChannelData), samples, 0, samples.Length);
        if (!samples.Any(value => value > 0.1f))
        {
            throw new CheckFailedException("the iOS mixer gave silence instead of the queued speech");
        }

        await drained.Task.WaitAsync(TimeSpan.FromSeconds(5));
        engine.Stop();
    }

    private static void CheckMicrophoneConversion()
    {
        using var format = new AVAudioFormat(48_000, 1);
        using var input = new AVAudioPcmBuffer(format, 960) { FrameLength = 960 };
        var signal = new float[960];
        Array.Fill(signal, 0.25f);
        Marshal.Copy(signal, 0, Marshal.ReadIntPtr(input.FloatChannelData), signal.Length);
        var received = 0;
        var nonzero = false;
        using var microphone = new IosMicrophone(bytes =>
        {
            received += bytes.Length;
            nonzero |= bytes.Span.ContainsAnyExcept((byte)0);
        });

        for (var i = 0; i < 50; i++)
        {
            microphone.Capture(input);
        }

        // A resampler can retain a partial buffer for its filter at the end of a stream.
        if (!nonzero || PcmAudio.Milliseconds(received) is < 980 or > 1000)
        {
            throw new CheckFailedException("the iOS microphone did not convert one second to the call rate");
        }
    }
}
#endif
