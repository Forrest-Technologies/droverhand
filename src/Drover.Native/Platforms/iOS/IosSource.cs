namespace Drover.Native.Platform;

/// <summary>The mixer converts this mono source to the current output route's rate and channel layout.</summary>
internal static class IosSource
{
    public static AVAudioSourceNode Connect(AVAudioEngine engine, int rate, IosPlayback playback, Action drained)
    {
        using var format = new AVAudioFormat(rate, 1);
        var source = new AVAudioSourceNode(format, new AVAudioSourceNodeRenderHandler3(Render));
        engine.AttachNode(source);
        if (OperatingSystem.IsIOSVersionAtLeast(27))
        {
            if (!engine.Connect(source, engine.MainMixerNode, format, out _))
            {
                source.Dispose();
                throw new DeviceCallFailedException("iOS could not connect the speaker.");
            }
        }
        else
        {
            engine.Connect(source, engine.MainMixerNode, format);
        }

        return source;

        unsafe int Render(ref bool silence, ref AudioTimeStamp timestamp, uint frames, AudioBuffers buffers)
        {
            // Apple owns the memory, valid only for the duration of this mono float callback.
            if (buffers.Count != 1 || buffers[0].Data == IntPtr.Zero || frames > buffers[0].DataByteSize / sizeof(float))
            {
                return -50; // paramErr
            }

            silence = false;
            var samples = new Span<float>((void*)buffers[0].Data, (int)frames);
            if (playback.Render(samples))
            {
                ThreadPool.QueueUserWorkItem(static notify => notify(), drained, preferLocal: false);
            }

            return 0;
        }
    }
}
