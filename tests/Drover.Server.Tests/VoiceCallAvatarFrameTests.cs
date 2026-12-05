namespace Drover.Server.Tests;

/// <summary>
/// The outgoing avatar picture queue of a live call. A fresher picture replaces one that is still waiting for the
/// call socket, so the sender writes the newest picture it has rather than the oldest. The sender is held at the
/// ready frame while two pictures are queued, so the replacement is decided before the sender can read either.
/// </summary>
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
        var session = new VoiceCallSession(plan, new SilentVoice(), socket, null!, new FakeTimeProvider(), NullLogger.Instance);
        session.UseAvatar(() => call, startOn: true);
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

    #endregion

    #region Private Methods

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

    private sealed class SilentVoice : IRealtimeVoiceSession
    {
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
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            yield break;
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    #endregion
}
