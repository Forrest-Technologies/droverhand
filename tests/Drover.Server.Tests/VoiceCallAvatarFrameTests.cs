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
    public async Task A_video_stall_falls_back_to_voice_without_ending_the_call()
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
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.AvatarUnavailable);
            await voice.Queue(new RealtimeAudioOut(new byte[] { 6, 7 }), ending.Token);
            await ExpectAudio(socket, [6, 7], ending.Token);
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
        ScriptedVoice voice, RecordingSocket socket, TimeProvider time, CallAvatar call)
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
        var session = new VoiceCallSession(plan, voice, socket, null!, time, NullLogger.Instance);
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

        #endregion

        #region Properties

        public Channel<(WebSocketMessageType Type, byte[] Bytes)> Sent { get; } =
            Channel.CreateUnbounded<(WebSocketMessageType Type, byte[] Bytes)>();

        public Task ReadyEntered => readyEntered.Task;

        #endregion

        #region Public Methods

        public void ReleaseReady() => readyGate.TrySetResult();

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

        #endregion

        #region Properties

        public Task QueuedTwo => queuedTwo.Task;

        #endregion

        #region Public Methods

        public void ReleasePair() => pairGate.TrySetResult();

        public void ReleaseThird() => more.TrySetResult();

        #endregion

        #region Interface Implementations

        public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken) => Task.CompletedTask;

        public Task Interrupt(CancellationToken cancellationToken) => Task.CompletedTask;

        public async IAsyncEnumerable<byte[]> Video([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            yield return startup;
            await pairGate.Task.WaitAsync(cancellationToken);
            yield return first;
            yield return second;
            queuedTwo.TrySetResult();
            await more.Task.WaitAsync(cancellationToken);
            yield return third;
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
