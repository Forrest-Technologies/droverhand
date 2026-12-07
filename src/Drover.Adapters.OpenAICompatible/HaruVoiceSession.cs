namespace Drover.Adapters.OpenAICompatible;

internal sealed class HaruVoiceSession(VoiceSocket socket) : IRealtimeVoiceSession
{
    #region Private Fields

    private const int FrameSamples = 3200;
    private const int FrameBytes = FrameSamples * RealtimeAudio.BytesPerSample;
    private const int SilenceFrames = 6;
    private const int SilenceRms = 220;
    private const int MaxAnswerCharacters = 8000;

    private readonly StringBuilder answer = new();
    private int quiet = SilenceFrames;

    #endregion

    #region Public Methods

    public async Task Configure(RealtimeVoiceOptions options, CancellationToken cancellationToken)
    {
        // The model goes in the first message so the server opens with these options.
        await socket.Send(new
        {
            type = "session.update",
            session = new
            {
                model = options.Model,
                modalities = (string[])["audio", "text"],
                instructions = CharacterCard(options),
                input_audio_format = "pcm_f32le",
                output_audio_format = "pcm16",
                sample_rate_hz = RealtimeAudio.SampleRate,
                audio = new
                {
                    input = new { sample_rate_hz = RealtimeAudio.SampleRate },
                    output = new { sample_rate_hz = RealtimeAudio.SampleRate },
                },
                turn_detection = (object?)null,
                extra_body = new { auto_response = true, speak_first = false },
            },
        }, cancellationToken);

        while (await socket.Receive(cancellationToken) is { } received)
        {
            using var message = received;
            switch (VoiceSocket.ReadString(message.RootElement, "type"))
            {
                case "session.created":
                    // The first append initializes the model and its audio is discarded upstream.
                    await SendAudio(new byte[FrameBytes], cancellationToken);
                    return;
                case "error":
                    var failure = VoiceSocket.DescribeError(message.RootElement);
                    throw new ModelProviderException(failure.Failure, failure.Message);
            }
        }

        throw ModelProviderException.FromNetwork();
    }

    #endregion

    #region Interface Implementations

    public ValueTask SendAudio(ReadOnlyMemory<byte> samples, CancellationToken cancellationToken)
    {
        if (samples.Length == 0)
        {
            return ValueTask.CompletedTask;
        }

        if (samples.Length % RealtimeAudio.BytesPerSample != 0)
        {
            throw new ModelProviderException(ModelFailure.Rejected, "The call received an incomplete audio sample.");
        }

        var pcm = new byte[samples.Length * 2];
        for (var offset = 0; offset < samples.Length; offset += RealtimeAudio.BytesPerSample)
        {
            var sample = BinaryPrimitives.ReadInt16LittleEndian(samples.Span[offset..]);
            BinaryPrimitives.WriteSingleLittleEndian(pcm.AsSpan(offset * 2), sample / 32768f);
        }

        // The upstream session buffers arbitrary input chunks into model frames.
        return socket.Send(new
        {
            type = "input_audio_buffer.append",
            audio = Convert.ToBase64String(pcm),
            format = "pcm_f32le",
            sample_rate_hz = RealtimeAudio.SampleRate,
        }, cancellationToken);
    }

    // Haru hears interruptions in the audio stream itself. It does not accept turn or tool commands.
    public ValueTask Interrupt(int heardMilliseconds, CancellationToken cancellationToken) => ValueTask.CompletedTask;

    public ValueTask Report(string workId, string text, CancellationToken cancellationToken) => ValueTask.CompletedTask;

    public async IAsyncEnumerable<RealtimeVoiceEvent> Read([EnumeratorCancellation] CancellationToken cancellationToken)
    {
        while (await socket.Receive(cancellationToken) is { } received)
        {
            using var message = received;
            foreach (var happened in Translate(message.RootElement))
            {
                yield return happened;
            }
        }

        if (quiet < SilenceFrames || answer.Length > 0)
        {
            yield return FinishAnswer();
        }
    }

    public ValueTask DisposeAsync()
    {
        socket.Dispose();
        return ValueTask.CompletedTask;
    }

    #endregion

    #region Private Methods

    private IEnumerable<RealtimeVoiceEvent> Translate(JsonElement message)
    {
        switch (VoiceSocket.ReadString(message, "type"))
        {
            case "response.output_audio_transcript.delta" when VoiceSocket.ReadString(message, "delta") is { Length: > 0 } delta:
                quiet = 0;
                var kept = Math.Min(delta.Length, MaxAnswerCharacters - answer.Length);
                if (kept > 0)
                {
                    answer.Append(delta.AsSpan(0, kept));
                    yield return new RealtimeBotSaying(delta[..kept]);
                }

                break;
            case "response.done" when quiet < SilenceFrames || answer.Length > 0:
                quiet = SilenceFrames;
                yield return FinishAnswer();
                break;
            case "response.output_audio.delta" when VoiceSocket.ReadString(message, "delta") is { } encoded
                && VoiceSocket.TryDecode(encoded, out var samples) && samples.Length % FrameBytes == 0:
                foreach (var happened in TranslateAudio(samples))
                {
                    yield return happened;
                }

                break;
            case "error":
                yield return VoiceSocket.DescribeError(message);
                break;
        }
    }

    private IEnumerable<RealtimeVoiceEvent> TranslateAudio(ReadOnlyMemory<byte> samples)
    {
        for (var offset = 0; offset < samples.Length; offset += FrameBytes)
        {
            var frame = samples.Slice(offset, FrameBytes);
            if (IsAudible(frame.Span))
            {
                quiet = 0;
            }
            else if (quiet < SilenceFrames && ++quiet == SilenceFrames)
            {
                // Haru emits audio through pauses and does not report turn boundaries.
                yield return FinishAnswer();
            }

            if (quiet < SilenceFrames)
            {
                yield return new RealtimeAudioOut(frame);
            }
        }
    }

    private RealtimeBotSaid FinishAnswer()
    {
        var text = answer.ToString();
        answer.Clear();
        return new RealtimeBotSaid(text);
    }

    private static bool IsAudible(ReadOnlySpan<byte> samples)
    {
        var power = 0L;
        for (var offset = 0; offset < samples.Length; offset += RealtimeAudio.BytesPerSample)
        {
            var sample = BinaryPrimitives.ReadInt16LittleEndian(samples[offset..]);
            power += sample * sample;
        }

        return power > (long)SilenceRms * SilenceRms * FrameSamples;
    }

    private static string CharacterCard(RealtimeVoiceOptions options)
    {
        var history = string.Join('\n', options.History.Select(turn => $"{(turn.FromBot ? "Bot" : "Caller")}: {turn.Text}"));
        return $"""
            You are the person described below, talking with the other person by voice.
            [Your Persona]
            {options.Instructions}
            [Your Backchannels]
            moderate
            [Situation]
            You are talking to the caller in a live voice conversation.
            {history}
            """;
    }

    #endregion
}
