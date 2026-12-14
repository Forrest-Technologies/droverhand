namespace Drover.Server.Tests;

public sealed class CellularMediaTests
{
    #region Tests

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ConnectorRequiresThePhoneToConfirmAnAgentHangup(bool confirmed)
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var frame = new byte[CellularMedia.FrameBytes];
        using var handset = new Handset(confirmed ? [0, .. frame, 5] : [0, .. frame]);
        socket.Queue([6], true);

        var running = Drover.Connector.ConnectorApi.RunCellularMedia(socket, handset, ending.Token);

        (await handset.Command.Task.WaitAsync(ending.Token)).Should().Equal((byte)6);
        running.IsCompleted.Should().BeFalse();
        handset.Respond.TrySetResult();
        (await socket.Sent.Reader.ReadAsync(ending.Token)).Should().Equal(frame);
        if (confirmed)
        {
            await running;
            socket.Closed.Should().BeTrue();
        }
        else
        {
            var finish = () => running;
            await finish.Should().ThrowAsync<IOException>();
            socket.Closed.Should().BeFalse();
        }
    }


    [Fact]
    public async Task AGoodbyeDrainsBeforeDisconnectAndWaitsForThePhone()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        await voice.Queue(new RealtimeAudioOut(new byte[] { 12, 34 }), ending.Token);
        await voice.Queue(new RealtimeToolRequested("finish", "end_call", "{ }"), ending.Token);

        var running = CellularMedia.Run(socket, voice, ending.Token, allowDisconnect: true);

        var farewell = await socket.Sent.Reader.ReadAsync(ending.Token);
        farewell.Should().HaveCount(CellularMedia.FrameBytes);
        farewell[0].Should().Be(12);
        (await socket.Sent.Reader.ReadAsync(ending.Token)).Should().Equal((byte)6);
        running.IsCompleted.Should().BeFalse();
        socket.CloseInput();
        await running;
    }

    [Theory]
    [InlineData(false, "end_call", "{}")]
    [InlineData(true, "other_tool", "{}")]
    [InlineData(true, "end_call", "null")]
    [InlineData(true, "end_call", "{")]
    [InlineData(true, "end_call", """{"destination":"another call"}""")]
    public async Task OnlyAnEmptyDisconnectRequestForTheCurrentBotCallIsAccepted(bool allowed, string name, string arguments)
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        await voice.Queue(new RealtimeToolRequested("finish", name, arguments), ending.Token);

        var run = () => CellularMedia.Run(socket, voice, ending.Token, allowDisconnect: allowed);

        await run.Should().ThrowAsync<ModelProviderException>();
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
    }

    [Fact]
    public async Task AdviceReachesTheProviderOnceAndNeverBecomesHandsetAudioOrATranscriptTurn()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        List<PhoneCallTurn> turns = [];
        Queue<string> notes = new();
        notes.Enqueue("Ask about Saturday.");
        socket.Queue(new byte[CellularMedia.FrameBytes], true);
        socket.Queue(new byte[CellularMedia.FrameBytes], true);
        socket.CloseInput();

        await CellularMedia.Run(socket, voice, ending.Token, turns.Add,
            takeGuidance: () => notes.TryDequeue(out var note) ? note : null);

        voice.Guidance.Should().Equal("Ask about Saturday.");
        turns.Should().BeEmpty();
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
    }


    [Fact]
    public async Task AFragmentedPcmFrameReachesTheLiveVoiceSession()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var frame = Enumerable.Range(0, CellularMedia.FrameBytes).Select(value => (byte)value).ToArray();
        socket.Queue(frame[..480], endOfMessage: false);
        socket.Queue(frame[480..], endOfMessage: true);
        socket.CloseInput();

        await CellularMedia.Run(socket, voice, ending.Token);

        var received = await voice.Audio.Reader.ReadAsync(ending.Token);
        received.Should().Equal(frame);
    }

    [Fact]
    public async Task ProviderAudioIsReframedWithoutAnUnboundedQueue()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var samples = Enumerable.Range(0, CellularMedia.FrameBytes * 2).Select(value => (byte)value).ToArray();
        await voice.Queue(new RealtimeAudioOut(samples.AsMemory(0, 701)), ending.Token);
        await voice.Queue(new RealtimeAudioOut(samples.AsMemory(701)), ending.Token);
        voice.Complete();

        await CellularMedia.Run(socket, voice, ending.Token);

        var first = await socket.Sent.Reader.ReadAsync(ending.Token);
        var second = await socket.Sent.Reader.ReadAsync(ending.Token);
        first.Should().Equal(samples[..CellularMedia.FrameBytes]);
        second.Should().Equal(samples[CellularMedia.FrameBytes..]);
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
    }

    [Fact]
    public async Task ProviderAudioIsPacedAndReportsItsFirstRealFrameOnce()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider(DateTimeOffset.Parse("2026-12-14T12:00:00Z", CultureInfo.InvariantCulture));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var firstAudio = 0;
        var firstAudioSent = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await voice.Queue(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes * 2]), ending.Token);
        voice.Complete();

        var running = CellularMedia.Run(
            socket,
            voice,
            TimeSpan.FromSeconds(1),
            TimeSpan.FromSeconds(1),
            time,
            ending.Token,
            onFirstAudio: () =>
            {
                firstAudio++;
                firstAudioSent.TrySetResult();
            });

        _ = await socket.Sent.Reader.ReadAsync(ending.Token);
        await firstAudioSent.Task.WaitAsync(ending.Token);
        firstAudio.Should().Be(1);
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
        time.Advance(TimeSpan.FromMilliseconds(CellularMedia.FrameMilliseconds - 1));
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
        time.Advance(TimeSpan.FromMilliseconds(1));
        _ = await socket.Sent.Reader.ReadAsync(ending.Token);
        await running;
        firstAudio.Should().Be(1);
    }

    [Fact]
    public async Task AProviderBurstOfTenSecondsLosesNoAudio()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var time = new FakeTimeProvider(DateTimeOffset.Parse("2026-12-14T12:00:00Z", CultureInfo.InvariantCulture))
        {
            AutoAdvanceAmount = TimeSpan.FromMilliseconds(CellularMedia.FrameMilliseconds),
        };
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var frames = 10_000 / CellularMedia.FrameMilliseconds;
        var samples = Enumerable.Range(0, CellularMedia.FrameBytes * frames).Select(value => (byte)value).ToArray();
        await voice.Queue(new RealtimeAudioOut(samples), ending.Token);
        voice.Complete();

        await CellularMedia.Run(
            socket,
            voice,
            TimeSpan.FromSeconds(1),
            TimeSpan.FromSeconds(1),
            time,
            ending.Token);

        List<byte> sent = [];
        while (socket.Sent.Reader.TryRead(out var frame))
        {
            sent.AddRange(frame);
        }

        sent.Should().Equal(samples);
    }

    [Fact]
    public async Task MoreThanThirtySecondsAheadFailsInsteadOfSilentlyDroppingSpeech()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        socket.HoldSends();
        var frames = (30_000 / CellularMedia.FrameMilliseconds) + 2;
        await voice.Queue(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes * frames]), ending.Token);

        var running = () => CellularMedia.Run(socket, voice, ending.Token);

        var problem = await running.Should().ThrowAsync<InvalidDataException>();
        problem.Which.Message.Should().Contain("more than 30 seconds");
    }

    [Fact]
    public async Task ReplyBoundariesPadPartialAudioWithoutJoiningTwoReplies()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var half = CellularMedia.FrameBytes / 2;
        await voice.Queue(new RealtimeAudioOut(Enumerable.Repeat((byte)7, half).ToArray()), ending.Token);
        await voice.Queue(new RealtimeBotSaid("First reply"), ending.Token);
        await voice.Queue(new RealtimeAudioOut(Enumerable.Repeat((byte)9, half).ToArray()), ending.Token);
        await voice.Queue(new RealtimeBotSaid("Second reply"), ending.Token);
        voice.Complete();

        await CellularMedia.Run(socket, voice, ending.Token);

        var first = await socket.Sent.Reader.ReadAsync(ending.Token);
        var second = await socket.Sent.Reader.ReadAsync(ending.Token);
        first[..half].Should().OnlyContain(value => value == 7);
        first[half..].Should().OnlyContain(value => value == 0);
        second[..half].Should().OnlyContain(value => value == 9);
        second[half..].Should().OnlyContain(value => value == 0);
    }

    [Fact]
    public async Task BargeInDiscardsAPartialFrameAndSignalsTheDevice()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        var firstAudio = 0;
        await voice.Queue(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes / 2]), ending.Token);
        await voice.Queue(new RealtimePersonStartedSpeaking(), ending.Token);
        voice.Complete();

        await CellularMedia.Run(socket, voice, ending.Token, onFirstAudio: () => firstAudio++);

        var signal = await socket.Sent.Reader.ReadAsync(ending.Token);
        signal.Should().Equal((byte)1);
        socket.Sent.Reader.TryRead(out _).Should().BeFalse();
        firstAudio.Should().Be(0);
    }

    [Fact]
    public async Task BargeInDropsBurstAudioAndFlushesBeforeAnyNewPlayback()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        socket.HoldSends();
        await voice.Queue(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes * 100]), ending.Token);
        var running = CellularMedia.Run(socket, voice, ending.Token);
        await socket.SendStarted.Task.WaitAsync(ending.Token);
        await voice.Queue(new RealtimePersonStartedSpeaking(), ending.Token);
        voice.Complete();
        socket.ReleaseSends();

        await running;

        List<byte[]> sent = [];
        while (socket.Sent.Reader.TryRead(out var bytes))
        {
            sent.Add(bytes);
        }

        sent.Should().HaveCountLessThanOrEqualTo(2);
        sent[^1].Should().Equal((byte)1);
    }

    [Fact]
    public async Task Finalized_provider_turns_are_reported_as_a_phone_transcript()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        List<PhoneCallTurn> turns = [];
        await voice.Queue(new RealtimePersonSaid("  The repair is ready.  "), ending.Token);
        await voice.Queue(new RealtimeBotSaying("Thanks"), ending.Token);
        await voice.Queue(new RealtimeBotSaid("  Thank you.  "), ending.Token);
        voice.Complete();

        await CellularMedia.Run(socket, voice, ending.Token, turns.Add);

        turns.Should().Equal(
            new PhoneCallTurn("user", "The repair is ready."),
            new PhoneCallTurn("assistant", "Thank you."));
    }

    [Theory]
    [InlineData(WebSocketMessageType.Text, CellularMedia.FrameBytes)]
    [InlineData(WebSocketMessageType.Binary, CellularMedia.FrameBytes - 1)]
    public async Task MalformedDeviceMessagesEndTheOtherSide(
        WebSocketMessageType messageType,
        int bytes)
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        socket.Queue(new byte[bytes], endOfMessage: true, messageType);

        var run = () => CellularMedia.Run(socket, voice, ending.Token);

        await run.Should().ThrowAsync<InvalidDataException>();
        await voice.ReadCancelled.Task.WaitAsync(ending.Token);
    }

    [Fact]
    public async Task AnOversizedFragmentedMessageIsRejectedBeforeMoreDataIsRead()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        socket.Queue(new byte[CellularMedia.FrameBytes], endOfMessage: false);
        socket.Queue([1], endOfMessage: true);

        var run = () => CellularMedia.Run(socket, voice, ending.Token);

        var problem = await run.Should().ThrowAsync<InvalidDataException>();
        problem.Which.Message.Should().Contain("exceeded");
        await voice.ReadCancelled.Task.WaitAsync(ending.Token);
    }

    [Fact]
    public async Task ProviderFailureIsReturnedAndCancelsDeviceInput()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        await voice.Queue(
            new RealtimeFailed(ModelFailure.Unreachable, "The live voice provider stopped."),
            ending.Token);

        var run = () => CellularMedia.Run(socket, voice, ending.Token);

        var problem = await run.Should().ThrowAsync<ModelProviderException>();
        problem.Which.Failure.Should().Be(ModelFailure.Unreachable);
        await socket.ReceiveCancelled.Task.WaitAsync(ending.Token);
    }

    [Fact]
    public async Task AStalledDeviceHasABoundedDeadline()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();

        var run = () => CellularMedia.Run(
            socket,
            voice,
            TimeSpan.FromMilliseconds(20),
            TimeSpan.FromSeconds(1),
            ending.Token);

        var problem = await run.Should().ThrowAsync<TimeoutException>();
        problem.Which.Message.Should().Be("The cellular device stopped sending audio.");
        await voice.ReadCancelled.Task.WaitAsync(ending.Token);
    }

    [Fact]
    public async Task StalledDevicePlaybackHasABoundedDeadline()
    {
        using var ending = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var socket = new ScriptedSocket();
        var voice = new ScriptedVoice();
        socket.HoldSends();
        await voice.Queue(new RealtimeAudioOut(new byte[CellularMedia.FrameBytes]), ending.Token);

        var run = () => CellularMedia.Run(
            socket,
            voice,
            TimeSpan.FromSeconds(1),
            TimeSpan.FromMilliseconds(20),
            ending.Token);

        var problem = await run.Should().ThrowAsync<TimeoutException>();
        problem.Which.Message.Should().Be("The cellular device stopped accepting audio.");
        await socket.ReceiveCancelled.Task.WaitAsync(ending.Token);
    }

    #endregion

    #region Test Doubles

    private sealed class Handset(byte[] records) : MemoryStream(records)
    {
        #region Properties

        public TaskCompletionSource<byte[]> Command { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource Respond { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Overrides

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Respond.Task.WaitAsync(cancellationToken);
            return await base.ReadAsync(buffer, cancellationToken);
        }

        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Command.TrySetResult(buffer.ToArray());
            return ValueTask.CompletedTask;
        }

        #endregion
    }

    private sealed class ScriptedSocket : WebSocket
    {
        #region Private Fields

        private readonly Channel<SocketFrame> incoming = Channel.CreateUnbounded<SocketFrame>();

        private TaskCompletionSource? sendGate;

        #endregion

        #region Properties

        public Channel<byte[]> Sent { get; } = Channel.CreateUnbounded<byte[]>();

        public TaskCompletionSource ReceiveCancelled { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource SendStarted { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        public bool Closed { get; private set; }

        public override WebSocketState State => WebSocketState.Open;

        public override string? SubProtocol => null;

        public override WebSocketCloseStatus? CloseStatus => null;

        public override string? CloseStatusDescription => null;

        #endregion

        #region Public Methods

        public void Queue(
            byte[] bytes,
            bool endOfMessage,
            WebSocketMessageType type = WebSocketMessageType.Binary) =>
            incoming.Writer.TryWrite(new(bytes, type, endOfMessage));

        public void HoldSends() =>
            sendGate = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public void ReleaseSends() => sendGate?.TrySetResult();

        public void CloseInput() =>
            incoming.Writer.TryWrite(new([], WebSocketMessageType.Close, EndOfMessage: true));

        #endregion

        #region Overrides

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
            CancellationToken cancellationToken)
        {
            Closed = closeStatus == WebSocketCloseStatus.NormalClosure;
            return Task.CompletedTask;
        }

        public override async Task<WebSocketReceiveResult> ReceiveAsync(
            ArraySegment<byte> buffer,
            CancellationToken cancellationToken)
        {
            try
            {
                var frame = await incoming.Reader.ReadAsync(cancellationToken);
                frame.Bytes.AsSpan().CopyTo(buffer.AsSpan());
                return new(frame.Bytes.Length, frame.Type, frame.EndOfMessage);
            }
            catch (OperationCanceledException)
            {
                ReceiveCancelled.TrySetResult();
                throw;
            }
        }

        public override async Task SendAsync(
            ArraySegment<byte> buffer,
            WebSocketMessageType messageType,
            bool endOfMessage,
            CancellationToken cancellationToken)
        {
            messageType.Should().Be(WebSocketMessageType.Binary);
            endOfMessage.Should().BeTrue();
            SendStarted.TrySetResult();
            if (sendGate is { } gate)
            {
                await gate.Task.WaitAsync(cancellationToken);
            }

            Sent.Writer.TryWrite([.. buffer]);
        }

        #endregion
    }


    private sealed class ScriptedVoice : IRealtimeVoiceSession
    {
        #region Private Fields

        private readonly Channel<RealtimeVoiceEvent> events = Channel.CreateUnbounded<RealtimeVoiceEvent>();

        #endregion

        #region Properties

        public List<string> Guidance { get; } = [];

        public Channel<byte[]> Audio { get; } = Channel.CreateUnbounded<byte[]>();

        public TaskCompletionSource ReadCancelled { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Public Methods

        public Task Queue(RealtimeVoiceEvent happened, CancellationToken cancellationToken) =>
            events.Writer.WriteAsync(happened, cancellationToken).AsTask();

        public void Complete() => events.Writer.TryComplete();

        #endregion

        #region Interface Implementations

        public ValueTask SendAudio(ReadOnlyMemory<byte> samples, CancellationToken cancellationToken) =>
            Audio.Writer.WriteAsync(samples.ToArray(), cancellationToken);

        public ValueTask SendGuidance(string text, CancellationToken cancellationToken)
        {
            Guidance.Add(text);
            return ValueTask.CompletedTask;
        }

        public ValueTask Interrupt(int heardMilliseconds, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public ValueTask Report(string workId, string text, CancellationToken cancellationToken) =>
            ValueTask.CompletedTask;

        public async IAsyncEnumerable<RealtimeVoiceEvent> Read(
            [EnumeratorCancellation] CancellationToken cancellationToken)
        {
            try
            {
                await foreach (var happened in events.Reader.ReadAllAsync(cancellationToken))
                {
                    yield return happened;
                }
            }
            finally
            {
                if (cancellationToken.IsCancellationRequested)
                {
                    ReadCancelled.TrySetResult();
                }
            }
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }


    private sealed record SocketFrame(byte[] Bytes, WebSocketMessageType Type, bool EndOfMessage);

    #endregion
}
