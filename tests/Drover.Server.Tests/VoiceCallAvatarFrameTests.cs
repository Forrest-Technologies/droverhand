namespace Drover.Server.Tests;

public sealed class VoiceCallAvatarFrameTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_freshest_of_two_queued_pictures_is_sent_then_the_next_picture_is_sent_normally()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        byte[] startup = [0];
        byte[] first = [1];
        byte[] second = [2];
        byte[] third = [3];
        var avatar = new ScriptedAvatar(startup, first, second, third);
        var socket = new RecordingSocket();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance);
        var session = CreateSession(new ScriptedVoice(), socket, new FakeTimeProvider(), call);
        var running = session.Run(CancellationToken.None, ending.Token);

        var initialFrame = await NextFrame(socket, ending.Token);
        initialFrame.Type.Should().Be(VoiceCallMessages.AvatarFrame);
        initialFrame.Jpeg.Should().Equal(startup);

        // Hold the actual ready frame while both subsequent pictures queue.
        await socket.ReadyEntered.WaitAsync(ending.Token);
        avatar.ReleasePair();
        await avatar.QueuedTwo.WaitAsync(ending.Token);
        socket.ReleaseReady();

        (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);
        (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(second);
        avatar.ReleaseThird();
        (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(third);

        await ending.CancelAsync();
        await running;
    }

    [Fact]
    public async Task Avatar_receives_speech_only_after_the_audio_write_completes()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            await NextFrame(socket, ending.Token);
            await NextFrame(socket, ending.Token);
            socket.HoldAudio();
            await voice.Queue(new RealtimeAudioOut(new byte[] { 1, 0, 2, 0, 3, 0 }), ending.Token);
            await socket.AudioEntered.WaitAsync(ending.Token);

            var beforeWrite = async () => await avatar.Speech.WaitAsync(TimeSpan.FromMilliseconds(150), ending.Token);
            await beforeWrite.Should().ThrowAsync<TimeoutException>();
            socket.ReleaseAudio();
            await ExpectAudio(socket, [1, 0, 2, 0, 3, 0], ending.Token);
            await avatar.Speech.WaitAsync(ending.Token);
        }
        finally
        {
            socket.ReleaseAudio();
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task Speech_pictures_carry_answer_relative_audio_positions()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            (await NextFrame(socket, ending.Token)).AvatarAudioMs.Should().BeNull();
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);
            var samples = new byte[48_000];
            samples[0] = 10;
            await voice.Queue(new RealtimeAudioOut(samples), ending.Token);
            await ExpectAudio(socket, samples, ending.Token);
            await avatar.Speech.WaitAsync(ending.Token);

            avatar.ReleasePair();
            var frame = await NextFrame(socket, ending.Token);
            if (frame.Jpeg is [1])
            {
                frame.AvatarAudioMs.Should().Be(0);
                frame = await NextFrame(socket, ending.Token);
            }

            frame.Jpeg.Should().Equal(2);
            frame.AvatarAudioMs.Should().Be(100);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task Queued_answers_keep_their_own_picture_positions()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            await NextFrame(socket, ending.Token);
            await NextFrame(socket, ending.Token);

            var firstAnswer = new byte[7200];
            firstAnswer[0] = 10;
            await voice.Queue(new RealtimeAudioOut(firstAnswer), ending.Token);
            await ExpectAudio(socket, firstAnswer, ending.Token);
            await voice.Queue(new RealtimeBotSaid(string.Empty), ending.Token);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.BotSaid);
            var secondAnswer = new byte[4800];
            await voice.Queue(new RealtimeAudioOut(secondAnswer), ending.Token);
            await ExpectAudio(socket, secondAnswer, ending.Token);
            await voice.Queue(new RealtimeBotSaying("Next answer"), ending.Token);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.BotSaying);
            await avatar.Speech.WaitAsync(ending.Token);

            avatar.ReleasePair();
            var frame = await NextFrame(socket, ending.Token);
            if (frame.Jpeg is [1])
            {
                frame = await NextFrame(socket, ending.Token);
            }

            frame.Jpeg.Should().Equal(2);
            (frame.AvatarAnswer, frame.AvatarAudioMs).Should().Be((1L, 100));
            avatar.ReleaseThird();
            frame = await NextFrame(socket, ending.Token);
            frame.Jpeg.Should().Equal(3);
            (frame.AvatarAnswer, frame.AvatarAudioMs).Should().Be((2L, 50));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task Barge_in_without_an_interrupt_starts_the_next_answer_with_a_new_picture_clock()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            await NextFrame(socket, ending.Token);
            await NextFrame(socket, ending.Token);

            await voice.Queue(new RealtimePersonStartedSpeaking(), ending.Token);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.PersonStarted);
            var straggler = new byte[4800];
            straggler[0] = 10;
            await voice.Queue(new RealtimeAudioOut(straggler), ending.Token);
            await ExpectAudio(socket, straggler, ending.Token);
            await voice.Queue(new RealtimePersonSaid(string.Empty), ending.Token);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.PersonSaid);
            var nextAnswer = new byte[4800];
            nextAnswer[0] = 20;
            await voice.Queue(new RealtimeAudioOut(nextAnswer), ending.Token);
            await ExpectAudio(socket, nextAnswer, ending.Token);
            await voice.Queue(new RealtimeBotSaying("Next answer"), ending.Token);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.BotSaying);

            avatar.ReleasePair();
            var frame = await NextFrame(socket, ending.Token);
            if (frame.Jpeg is [1])
            {
                frame = await NextFrame(socket, ending.Token);
            }

            frame.Jpeg.Should().Equal(2);
            (frame.AvatarAnswer, frame.AvatarAudioMs).Should().Be((2L, 0));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Audio_backlog_allows_a_fresh_picture_after_two_seconds(bool pictureMarkerFirst)
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            await NextFrame(socket, ending.Token);
            await socket.ReadyEntered.WaitAsync(ending.Token);
            time.Advance(TimeSpan.FromSeconds(2));
            if (!pictureMarkerFirst)
            {
                await voice.Queue(new RealtimeAudioOut(new byte[] { 6, 7 }), ending.Token);
                await voice.Queue(new RealtimeAudioOut(new byte[] { 4, 5 }), ending.Token);
            }

            avatar.ReleasePair();
            await avatar.QueuedTwo.WaitAsync(ending.Token);
            if (pictureMarkerFirst)
            {
                await voice.Queue(new RealtimeAudioOut(new byte[] { 4, 5 }), ending.Token);
            }

            socket.ReleaseReady();
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);
            if (!pictureMarkerFirst)
            {
                await ExpectAudio(socket, [6, 7], ending.Token);
            }

            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(2);
            await ExpectAudio(socket, [4, 5], ending.Token);
        }
        finally
        {
            socket.ReleaseReady();
            await ending.CancelAsync();
            await running;
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task A_held_picture_yields_to_audio_or_expires_and_the_next_picture_recovers(bool withAudio)
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.AvatarFrame);
            await socket.ReadyEntered.WaitAsync(ending.Token);
            avatar.ReleasePair();
            await avatar.QueuedTwo.WaitAsync(ending.Token);

            if (withAudio)
            {
                await voice.Queue(new RealtimeAudioOut(new byte[] { 4, 5 }), ending.Token);
                await voice.Queue(new RealtimeAudioOut(new byte[] { 6, 7 }), ending.Token);
            }
            else
            {
                time.Advance(TimeSpan.FromSeconds(1));
                await voice.Queue(new RealtimeBotSaying("Still talking"), ending.Token);
            }

            socket.ReleaseReady();
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);
            if (withAudio)
            {
                await ExpectAudio(socket, [4, 5], ending.Token);
                await ExpectAudio(socket, [6, 7], ending.Token);
            }
            else
            {
                (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.BotSaying);
            }

            avatar.ReleaseThird();
            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(3);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task A_video_stall_falls_back_and_the_next_source_frame_recovers()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.AvatarFrame);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);

            time.Advance(TimeSpan.FromSeconds(3));
            avatar.ReleasePair();
            await avatar.QueuedTwo.WaitAsync(ending.Token);
            var frame = await NextFrame(socket, ending.Token);
            if (frame.Jpeg is [1])
            {
                frame = await NextFrame(socket, ending.Token);
            }

            frame.Jpeg.Should().Equal(2);
            time.Advance(TimeSpan.FromSeconds(3));
            await voice.Queue(new RealtimeAudioOut(new byte[] { 4, 5 }), ending.Token);
            await ExpectAudio(socket, [4, 5], ending.Token);

            time.Advance(TimeSpan.FromSeconds(1));
            (await NextFrame(socket, ending.Token)).Type.Should().Be("avatar_stalled");
            avatar.ReleaseThird();
            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(3);
            await voice.Queue(new RealtimeAudioOut(new byte[] { 6, 7 }), ending.Token);
            await ExpectAudio(socket, [6, 7], ending.Token);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task Binary_video_mode_sends_compact_binary_avatar_frames_without_base64_and_preserves_timing()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar([0], [1], [2], [3]);
        var socket = new RecordingSocket();
        var voice = new ScriptedVoice();
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        var running = CreateSession(voice, socket, time, call, binaryVideo: true).Run(CancellationToken.None, ending.Token);

        try
        {
            socket.ReleaseReady();
            var (initialType, initialBytes) = await socket.Sent.Reader.ReadAsync(ending.Token);
            initialType.Should().Be(WebSocketMessageType.Binary);
            VoiceCallBinary.TryReadAvatarFrame(initialBytes, out var initialJpeg, out var initialAnswer, out var initialMs)
                .Should().BeTrue();
            initialJpeg.ToArray().Should().Equal(0);
            initialAnswer.Should().BeNull();
            initialMs.Should().BeNull();

            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);

            var samples = new byte[48_000];
            samples[0] = 10;
            await voice.Queue(new RealtimeAudioOut(samples), ending.Token);
            await ExpectAudio(socket, samples, ending.Token);
            await avatar.Speech.WaitAsync(ending.Token);

            avatar.ReleasePair();
            var (frameType, frameBytes) = await socket.Sent.Reader.ReadAsync(ending.Token);
            frameType.Should().Be(WebSocketMessageType.Binary);
            VoiceCallBinary.TryReadAvatarFrame(frameBytes, out var jpeg, out var answer, out var audioMs).Should().BeTrue();
            if (jpeg.SequenceEqual((byte[])[1]))
            {
                (answer, audioMs).Should().Be((1L, 0));
                (frameType, frameBytes) = await socket.Sent.Reader.ReadAsync(ending.Token);
                frameType.Should().Be(WebSocketMessageType.Binary);
                VoiceCallBinary.TryReadAvatarFrame(frameBytes, out jpeg, out answer, out audioMs).Should().BeTrue();
            }

            jpeg.ToArray().Should().Equal(2);
            (answer, audioMs).Should().Be((1L, 100));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    #endregion

    #region Private Methods

    private static VoiceCallSession CreateSession(
        ScriptedVoice voice, RecordingSocket socket, TimeProvider time, CallAvatar call, bool binaryVideo = false)
    {
        var plan = new CallPlan
        {
            SpaceId = Guid.NewGuid(),
            UserId = Guid.NewGuid(),
            ThreadId = Guid.NewGuid(),
            BotId = Guid.NewGuid(),
            Model = "realtime-1",
            Voice = "alloy",
            MaxMinutes = null,
            Adapter = null!,
            Endpoint = null!,
            Policy = null!,
            Options = null!,
        };
        var transcripts = new VoiceService(null!, [], [], [], null!, null!, null!, null!, time,
            NullLogger<VoiceService>.Instance);
        var session = new VoiceCallSession(plan, voice, socket, transcripts, time, NullLogger.Instance, binaryVideo);
        session.UseAvatar(() => call, startOn: true);
        return session;
    }

    private static async Task ExpectAudio(RecordingSocket socket, byte[] expected, CancellationToken cancellationToken)
    {
        var (type, bytes) = await socket.Sent.Reader.ReadAsync(cancellationToken);
        type.Should().Be(WebSocketMessageType.Binary);
        bytes.Should().Equal(expected);
    }

    private static async Task<VoiceCallFrame> NextFrame(RecordingSocket socket, CancellationToken cancellationToken)
    {
        var (_, bytes) = await socket.Sent.Reader.ReadAsync(cancellationToken);
        return JsonSerializer.Deserialize<VoiceCallFrame>(bytes, json)!;
    }

    #endregion

    #region Nested Types

    private sealed class RecordingSocket : WebSocket
    {
        #region Private Fields

        private readonly TaskCompletionSource readyGate = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private readonly TaskCompletionSource readyEntered = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private TaskCompletionSource? audioGate;

        private readonly TaskCompletionSource audioEntered = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Properties

        public Channel<(WebSocketMessageType Type, byte[] Bytes)> Sent { get; } =
            Channel.CreateUnbounded<(WebSocketMessageType Type, byte[] Bytes)>();

        public Task ReadyEntered => readyEntered.Task;

        public Task AudioEntered => audioEntered.Task;

        #endregion

        #region Public Methods

        public void ReleaseReady() => readyGate.TrySetResult();

        public void HoldAudio() => audioGate = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public void ReleaseAudio() => audioGate?.TrySetResult();

        #endregion

        #region Overrides

        public override WebSocketState State => WebSocketState.Open;

        public override string? SubProtocol => null;

        public override WebSocketCloseStatus? CloseStatus => null;

        public override string? CloseStatusDescription => null;

        public override void Abort()
        {
        }

        public override void Dispose()
        {
        }

        public override Task CloseAsync(
            WebSocketCloseStatus closeStatus,
            string? statusDescription,
            CancellationToken cancellationToken) => Task.CompletedTask;

        public override Task CloseOutputAsync(
            WebSocketCloseStatus closeStatus,
            string? statusDescription,
            CancellationToken cancellationToken) => Task.CompletedTask;

        public override async Task<WebSocketReceiveResult> ReceiveAsync(
            ArraySegment<byte> buffer,
            CancellationToken cancellationToken)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            return new WebSocketReceiveResult(0, WebSocketMessageType.Close, false);
        }

        public override Task SendAsync(
            ArraySegment<byte> buffer,
            WebSocketMessageType messageType,
            bool endOfMessage,
            CancellationToken cancellationToken)
        {
            return Send(buffer, messageType, cancellationToken);
        }

        #endregion

        #region Private Methods

        private async Task Send(ArraySegment<byte> buffer, WebSocketMessageType messageType, CancellationToken cancellationToken)
        {
            if (messageType is WebSocketMessageType.Text
                && JsonSerializer.Deserialize<VoiceCallFrame>(buffer.AsSpan(), json)?.Type is VoiceCallMessages.Ready)
            {
                readyEntered.TrySetResult();
                await readyGate.Task.WaitAsync(cancellationToken);
            }

            if (messageType is WebSocketMessageType.Binary && audioGate is { } gate)
            {
                audioEntered.TrySetResult();
                await gate.Task.WaitAsync(cancellationToken);
            }

            Sent.Writer.TryWrite((messageType, buffer.AsSpan().ToArray()));
        }

        #endregion
    }

    private sealed class ScriptedAvatar(byte[] startup, byte[] first, byte[] second, byte[] third) : ILiveAvatar
    {
        #region Private Fields

        private readonly TaskCompletionSource pairGate = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private readonly TaskCompletionSource more = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private readonly TaskCompletionSource queuedTwo = new(TaskCreationOptions.RunContinuationsAsynchronously);

        private readonly TaskCompletionSource speech = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Properties

        public Task QueuedTwo => queuedTwo.Task;

        public Task Speech => speech.Task;

        #endregion

        #region Public Methods

        public void ReleasePair() => pairGate.TrySetResult();

        public void ReleaseThird() => more.TrySetResult();

        #endregion

        #region Interface Implementations

        public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken)
        {
            if (pcm.Span.ContainsAnyExcept((byte)0))
            {
                speech.TrySetResult();
            }

            return Task.CompletedTask;
        }

        public Task Interrupt(CancellationToken cancellationToken) => Task.CompletedTask;

        public async IAsyncEnumerable<LiveAvatarFrame> Video([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            yield return new(startup);
            await pairGate.Task.WaitAsync(cancellationToken);
            yield return new(first, 90_000);
            yield return new(second, 99_000);
            queuedTwo.TrySetResult();
            await more.Task.WaitAsync(cancellationToken);
            yield return new(third, 108_000);
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            yield break;
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    private sealed class ScriptedVoice : IRealtimeVoiceSession
    {
        #region Private Fields

        private readonly Channel<(RealtimeVoiceEvent Event, TaskCompletionSource Queued)> events =
            Channel.CreateUnbounded<(RealtimeVoiceEvent, TaskCompletionSource)>();

        #endregion

        #region Public Methods

        public async Task Queue(RealtimeVoiceEvent happened, CancellationToken cancellationToken)
        {
            var queued = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            await events.Writer.WriteAsync((happened, queued), cancellationToken);
            await queued.Task.WaitAsync(cancellationToken);
        }

        #endregion

        #region Interface Implementations

        public ValueTask SendAudio(ReadOnlyMemory<byte> samples, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public ValueTask Interrupt(int heardMilliseconds, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public ValueTask Report(string workId, string text, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public async IAsyncEnumerable<RealtimeVoiceEvent> Read(
            [EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await foreach (var (happened, queued) in events.Reader.ReadAllAsync(cancellationToken))
            {
                yield return happened;
                queued.TrySetResult();
            }
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    #endregion
}
