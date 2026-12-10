namespace Drover.Server.Tests;

/// <summary>
/// A call's avatar pictures are only sent as fast as its client shows them, so a slow connection or a slow screen
/// gets fewer pictures and never older ones, and a face may start connecting before the call that shows it runs.
/// </summary>
public sealed class VoiceCallAvatarFlowTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private static readonly TimeSpan quiet = TimeSpan.FromMilliseconds(150);

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_client_that_has_not_shown_its_pictures_is_sent_no_more_until_it_says_it_has()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var avatar = new FedAvatar();
        var socket = new TwoWaySocket();
        var running = CreateSession(socket, new FakeTimeProvider(), avatar, avatarAcks: true).Run(CancellationToken.None, ending.Token);

        try
        {
            var sent = await FillTheWay(avatar, socket, ending.Token);

            // As many pictures as may be on their way are, and none has been shown: the next ones wait, the newest
            // replacing the older.
            await avatar.Show([100], ending.Token);
            await avatar.Show([101], ending.Token);
            await NothingIsSent(socket, ending.Token);

            socket.Say(new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = 1 });
            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(101);

            // Again the way is full, so the next one waits for the client once more.
            await avatar.Show([102], ending.Token);
            await NothingIsSent(socket, ending.Token);
            socket.Say(new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = sent + 1 });
            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(102);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task A_client_cannot_acknowledge_pictures_it_was_never_sent()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var avatar = new FedAvatar();
        var socket = new TwoWaySocket();
        var running = CreateSession(socket, new FakeTimeProvider(), avatar, avatarAcks: true).Run(CancellationToken.None, ending.Token);

        try
        {
            var sent = await FillTheWay(avatar, socket, ending.Token);
            socket.Say(new VoiceCallFrame(VoiceCallMessages.AvatarAck) { Frames = long.MaxValue });

            // The count is taken as everything sent so far and no more, so the way fills again as it did before.
            for (var picture = 0; picture < sent; picture++)
            {
                await avatar.Show([(byte)(50 + picture)], ending.Token);
                (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal((byte)(50 + picture));
            }

            await avatar.Show([100], ending.Token);
            await NothingIsSent(socket, ending.Token);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task A_client_that_stops_saying_what_it_has_shown_is_sent_no_more_however_long_it_takes()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var time = new FakeTimeProvider();
        var avatar = new FedAvatar();
        var socket = new TwoWaySocket();
        var running = CreateSession(socket, time, avatar, avatarAcks: true).Run(CancellationToken.None, ending.Token);

        try
        {
            await FillTheWay(avatar, socket, ending.Token);

            // Pictures sent on a clock would queue behind the ones not yet shown, which is how lips fall behind words.
            for (var picture = 0; picture < 5; picture++)
            {
                time.Advance(TimeSpan.FromSeconds(2));
                await avatar.Show([(byte)(100 + picture)], ending.Token);
            }

            await NothingIsSent(socket, ending.Token);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task An_empty_picture_is_not_sent_and_takes_no_place_on_the_way()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var avatar = new FedAvatar();
        var socket = new TwoWaySocket();
        var running = CreateSession(socket, new FakeTimeProvider(), avatar, avatarAcks: true)
            .Run(CancellationToken.None, ending.Token);

        try
        {
            for (var empty = 0; empty <= VoiceCallSession.MaxAvatarFramesInFlight; empty++)
            {
                await avatar.Show([], ending.Token);
            }

            // A client never acknowledges a picture it cannot show, so had these counted the way would be full,
            // and had one been sent it would be the first thing read here.
            (await FillTheWay(avatar, socket, ending.Token)).Should().Be(VoiceCallSession.MaxAvatarFramesInFlight);
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task A_client_that_sends_no_acknowledgements_gets_every_picture()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var avatar = new FedAvatar();
        var socket = new TwoWaySocket();
        var running = CreateSession(socket, new FakeTimeProvider(), avatar, avatarAcks: false).Run(CancellationToken.None, ending.Token);

        try
        {
            await avatar.Show([0], ending.Token);
            (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(0);
            (await NextFrame(socket, ending.Token)).Type.Should().Be(VoiceCallMessages.Ready);

            foreach (var picture in (byte[])[1, 2, 3, 4])
            {
                await avatar.Show([picture], ending.Token);
                (await NextFrame(socket, ending.Token)).Jpeg.Should().Equal(picture);
            }
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task A_face_connected_ahead_of_its_call_shows_its_pictures_once_the_call_runs_it()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(20));
        var avatar = new FedAvatar();
        var opened = 0;
        var call = new CallAvatar(
            (show, stopped) =>
            {
                opened++;
                return show(avatar, stopped);
            },
            NullLogger.Instance);

        call.Connect(ending.Token);
        await avatar.Primed.WaitAsync(ending.Token);
        var shown = Channel.CreateUnbounded<byte[]>();
        var running = call.Run((jpeg, _) => shown.Writer.TryWrite(jpeg), () => { }, () => { }, ending.Token);
        await avatar.Show([7], ending.Token);

        (await shown.Reader.ReadAsync(ending.Token)).Should().Equal(7);
        opened.Should().Be(1, "the call runs the session that was already connected");

        await ending.CancelAsync();
        await running;
    }

    [Fact]
    public async Task A_face_connected_ahead_of_a_call_that_never_ran_is_let_go()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var avatar = new FedAvatar();
        var closed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var call = new CallAvatar(
            async (show, stopped) =>
            {
                try
                {
                    await show(avatar, stopped);
                }
                finally
                {
                    closed.TrySetResult();
                }
            },
            NullLogger.Instance);

        call.Connect(cancellation);
        await avatar.Primed.WaitAsync(cancellation);
        await call.Abandon();

        closed.Task.IsCompletedSuccessfully.Should().BeTrue("the provider's session is closed before the request ends");
    }

    #endregion

    #region Private Methods

    private static VoiceCallSession CreateSession(TwoWaySocket socket, TimeProvider time, FedAvatar avatar, bool avatarAcks)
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
        var session = new VoiceCallSession(
            plan, new SilentVoice(), socket, transcripts, time, NullLogger.Instance, binaryVideo: false, avatarAcks);
        var call = new CallAvatar((stream, stopped) => stream(avatar, stopped), NullLogger.Instance, time);
        session.UseAvatar(() => call, startOn: true);
        return session;
    }

    /// <summary>Sends as many pictures as may be on their way to a client that has shown none. How many that was.</summary>
    private static async Task<int> FillTheWay(FedAvatar avatar, TwoWaySocket socket, CancellationToken cancellationToken)
    {
        // The call says it is ready once, before or after the first picture, so that one may come either side.
        await avatar.Show([0], cancellationToken);
        var first = await NextFrame(socket, cancellationToken);
        if (first.Type == VoiceCallMessages.Ready)
        {
            first = await NextFrame(socket, cancellationToken);
        }
        else
        {
            (await NextFrame(socket, cancellationToken)).Type.Should().Be(VoiceCallMessages.Ready);
        }

        first.Jpeg.Should().Equal(0);

        for (var picture = 1; picture < VoiceCallSession.MaxAvatarFramesInFlight; picture++)
        {
            await avatar.Show([(byte)picture], cancellationToken);
            (await NextFrame(socket, cancellationToken)).Jpeg.Should().Equal((byte)picture);
        }

        return VoiceCallSession.MaxAvatarFramesInFlight;
    }

    private static async Task NothingIsSent(TwoWaySocket socket, CancellationToken cancellationToken)
    {
        using var waiting = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        waiting.CancelAfter(quiet);
        var read = async () => await socket.Sent.Reader.ReadAsync(waiting.Token);

        await read.Should().ThrowAsync<OperationCanceledException>();
        cancellationToken.IsCancellationRequested.Should().BeFalse();
    }

    private static async Task<VoiceCallFrame> NextFrame(TwoWaySocket socket, CancellationToken cancellationToken) =>
        JsonSerializer.Deserialize<VoiceCallFrame>(await socket.Sent.Reader.ReadAsync(cancellationToken), json)!;

    #endregion

    #region Nested Types

    /// <summary>A socket that keeps what the call sends and hands the call what the test says the client sent.</summary>
    private sealed class TwoWaySocket : WebSocket
    {
        #region Private Fields

        private readonly Channel<byte[]> commands = Channel.CreateUnbounded<byte[]>();

        #endregion

        #region Properties

        public Channel<byte[]> Sent { get; } = Channel.CreateUnbounded<byte[]>();

        #endregion

        #region Public Methods

        public void Say(VoiceCallFrame command) => commands.Writer.TryWrite(JsonSerializer.SerializeToUtf8Bytes(command, json));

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
            var command = await commands.Reader.ReadAsync(cancellationToken);
            command.CopyTo(buffer.AsSpan());
            return new WebSocketReceiveResult(command.Length, WebSocketMessageType.Text, true);
        }

        public override Task SendAsync(
            ArraySegment<byte> buffer,
            WebSocketMessageType messageType,
            bool endOfMessage,
            CancellationToken cancellationToken)
        {
            Sent.Writer.TryWrite([.. buffer]);
            return Task.CompletedTask;
        }

        #endregion
    }

    /// <summary>A face that shows the pictures a test gives it, and says when the call has taken each one.</summary>
    private sealed class FedAvatar : ILiveAvatar
    {
        #region Private Fields

        private readonly Channel<(LiveAvatarFrame Frame, TaskCompletionSource Taken)> pictures =
            Channel.CreateUnbounded<(LiveAvatarFrame, TaskCompletionSource)>();

        private readonly TaskCompletionSource primed = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Properties

        public Task Primed => primed.Task;

        #endregion

        #region Public Methods

        public async Task Show(byte[] jpeg, CancellationToken cancellationToken)
        {
            var taken = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            await pictures.Writer.WriteAsync((new(jpeg), taken), cancellationToken);
            await taken.Task.WaitAsync(cancellationToken);
        }

        #endregion

        #region Interface Implementations

        public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken)
        {
            primed.TrySetResult();
            return Task.CompletedTask;
        }

        public Task Interrupt(CancellationToken cancellationToken) => Task.CompletedTask;

        public async IAsyncEnumerable<LiveAvatarFrame> Video([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await foreach (var (frame, taken) in pictures.Reader.ReadAllAsync(cancellationToken))
            {
                yield return frame;
                taken.TrySetResult();
            }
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

        public async IAsyncEnumerable<RealtimeVoiceEvent> Read([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            yield break;
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    #endregion
}
