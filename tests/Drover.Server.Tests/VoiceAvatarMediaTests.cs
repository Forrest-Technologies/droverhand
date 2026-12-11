namespace Drover.Server.Tests;

public sealed class VoiceAvatarMediaTests
{
    #region Public Methods

    [Fact]
    public void Pcm_conversion_keeps_its_phase_across_call_frames_and_resets_on_an_interrupt()
    {
        var resample = new AvatarPcm();
        byte[] first = [0, 0, 60, 0];
        byte[] second = [120, 0, 180, 0, 240, 0, 44, 1, 104, 1];

        resample.FromCall(first).Should().BeEmpty();
        resample.FromCall(second).Should().Equal(20, 0, 100, 0, 200, 0, 24, 1);
        resample.Reset();
        resample.FromCall(first).Should().BeEmpty();
        resample.FromCall([120, 0]).Should().Equal(20, 0, 100, 0);
    }

    [Fact]
    public async Task Speech_during_video_setup_does_not_close_the_avatar_session()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var connected = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var avatar = new RecordingAvatar();
        var call = new CallAvatar(async (show, stopped) =>
        {
            await connected.Task.WaitAsync(stopped);
            await show(avatar, stopped);
        }, NullLogger.Instance);
        var running = call.Run((_, _) => { }, () => { }, () => { }, ending.Token);

        for (var chunk = 0; chunk < 150; chunk++)
        {
            call.Speak(new byte[] { 1, 2, 3, 4, 5, 6 });
        }

        call.Interrupt();
        connected.SetResult();
        (await avatar.Speech.Reader.ReadAsync(ending.Token)).Should().OnlyContain(sample => sample == 0);
        call.Speak(new byte[] { 30, 0, 60, 0, 90, 0 });
        (await avatar.Speech.Reader.ReadAsync(ending.Token)).Should().Equal(40, 0, 80, 0);
        call.Interrupt();
        await avatar.Cleared.Task.WaitAsync(ending.Token);

        await ending.CancelAsync();
        await running;
    }

    [Fact]
    public void Pcm_conversion_keeps_a_sample_split_across_call_frames()
    {
        var resample = new AvatarPcm();

        resample.FromCall([0, 0, 60]).Should().BeEmpty();
        resample.FromCall([0, 120, 0, 180, 0, 240, 0, 44, 1, 104, 1]).Should().Equal(20, 0, 100, 0, 200, 0, 24, 1);
    }

    [Fact]
    public async Task Speech_the_client_drops_after_an_interruption_is_not_said_by_the_avatar()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance);
        var running = call.Run((_, _) => { }, () => { }, () => { }, ending.Token);
        (await avatar.Next(ending.Token)).Should().Be("speak 3200");

        call.Speak(new byte[6]);
        (await avatar.Next(ending.Token)).Should().Be("speak 4");
        call.Interrupt();
        (await avatar.Next(ending.Token)).Should().Be("clear");
        call.Speak(new byte[12]);
        call.Resume();
        call.Speak(new byte[6]);
        (await avatar.Next(ending.Token)).Should().Be("speak 4");

        await ending.CancelAsync();
        await running;
    }

    [Fact]
    public async Task Speech_still_held_by_the_avatar_after_a_quiet_pause_is_cleared_before_the_next_answer()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance, time);
        var running = call.Run((_, _) => { }, () => { }, () => { }, ending.Token);
        (await avatar.Next(ending.Token)).Should().Be("speak 3200");

        // 100 ms of speech, then more while it is still being heard: one answer, nothing cleared.
        call.Speak(new byte[4806]);
        (await avatar.Next(ending.Token)).Should().Be("speak 3204");
        time.Advance(TimeSpan.FromMilliseconds(50));
        call.Speak(new byte[6]);
        (await avatar.Next(ending.Token)).Should().Be("speak 4");

        // Long after all of it was due, the next answer starts from an empty avatar.
        time.Advance(TimeSpan.FromSeconds(2));
        call.Speak(new byte[6]);
        (await avatar.Next(ending.Token)).Should().Be("clear");
        (await avatar.Next(ending.Token)).Should().Be("speak 4");

        await ending.CancelAsync();
        await running;
    }

    [Fact]
    public async Task Pictures_wait_for_the_provider_clear_before_using_the_new_answer_clock()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(5));
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance);
        var pictures = Channel.CreateUnbounded<(byte[] Jpeg, CallAvatar.SpeechPosition? Timing)>();
        var running = call.Run((jpeg, timing) => pictures.Writer.TryWrite((jpeg, timing)),
            () => { }, () => { }, ending.Token);

        try
        {
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            avatar.HoldClear();
            call.Interrupt();
            (await avatar.Next(ending.Token)).Should().Be("clear");
            call.Resume();
            call.Speak(new byte[4800], answer: 2);
            await avatar.Picture(new LiveAvatarFrame([1], 9000), ending.Token);
            pictures.Reader.TryRead(out _).Should().BeFalse();

            avatar.ReleaseClear();
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            await avatar.Picture(new LiveAvatarFrame([2], 18_000), ending.Token);
            var shown = await pictures.Reader.ReadAsync(ending.Token);
            shown.Jpeg.Should().Equal(2);
            shown.Timing.Should().Be(new CallAvatar.SpeechPosition(2, 0));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }
    }

    [Fact]
    public async Task Pictures_of_a_face_that_says_when_it_talks_are_placed_from_when_it_starts_talking()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance, time);
        var pictures = Channel.CreateUnbounded<CallAvatar.SpeechPosition?>();
        var running = call.Run((_, timing) => pictures.Writer.TryWrite(timing), () => { }, () => { }, ending.Token);

        try
        {
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");

            // One second of the first answer. The face goes on idling for 400 ms before it starts on it.
            call.Speak(new byte[48_000], answer: 1);
            (await avatar.Next(ending.Token)).Should().Be("speak 32000");
            await Placed(new([1], 0, Speaking: false), null);
            await Placed(new([2], 27_000, Speaking: false), null);
            await Placed(new([3], 36_000, Speaking: true), new(1, 0));
            await Placed(new([4], 45_000, Speaking: true), new(1, 100));
            await Placed(new([5], 81_000, Speaking: true), new(1, 500));

            // It cannot have said more than it was given, however late it says it stopped.
            await Placed(new([6], 135_000, Speaking: true), new(1, 1000));
            time.Advance(TimeSpan.FromMilliseconds(1300));
            await Placed(new([7], 144_000, Speaking: false), new(1, 1000));

            // More of the same answer after a short pause: the face starts again where that speech began.
            call.Speak(new byte[9_600], answer: 1, answerByteOffset: 48_000);
            (await avatar.Next(ending.Token)).Should().Be("speak 6400");
            await Placed(new([8], 153_000, Speaking: false), null);
            await Placed(new([9], 162_000, Speaking: true), new(1, 1000));
            await Placed(new([10], 166_500, Speaking: true), new(1, 1050));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }

        async Task Placed(LiveAvatarFrame frame, CallAvatar.SpeechPosition? expected)
        {
            await avatar.Picture(frame, ending.Token);
            (await pictures.Reader.ReadAsync(ending.Token)).Should().Be(expected);
        }
    }

    [Fact]
    public async Task A_face_that_stops_early_by_its_picture_clock_has_still_said_all_it_was_given()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance, time);
        var pictures = Channel.CreateUnbounded<CallAvatar.SpeechPosition?>();
        var running = call.Run((_, timing) => pictures.Writer.TryWrite(timing), () => { }, () => { }, ending.Token);

        try
        {
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            call.Speak(new byte[4_800], answer: 1);
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            await Placed(new([1], 9_000, Speaking: true), new(1, 0));
            await Placed(new([2], 16_200, Speaking: true), new(1, 80));

            // Speech sent a moment ago may not have reached it, so a quiet picture now proves nothing.
            await Placed(new([3], 18_000, Speaking: false), null);

            // The next answer follows on within the pause that would clear the face, and starts where it begins.
            time.Advance(TimeSpan.FromMilliseconds(400));
            call.Speak(new byte[4_800], answer: 2);
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            await Placed(new([4], 54_000, Speaking: true), new(2, 0));
            await Placed(new([5], 58_500, Speaking: true), new(2, 50));
            time.Advance(TimeSpan.FromMilliseconds(300));
            await Placed(new([6], 60_000, Speaking: false), new(2, 100));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }

        async Task Placed(LiveAvatarFrame frame, CallAvatar.SpeechPosition? expected)
        {
            await avatar.Picture(frame, ending.Token);
            (await pictures.Reader.ReadAsync(ending.Token)).Should().Be(expected);
        }
    }

    [Fact]
    public async Task A_face_that_never_says_it_started_talking_is_placed_from_when_speech_was_sent()
    {
        using var ending = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        ending.CancelAfter(TimeSpan.FromSeconds(10));
        var time = new FakeTimeProvider();
        var avatar = new ScriptedAvatar();
        var call = new CallAvatar((show, stopped) => show(avatar, stopped), NullLogger.Instance, time);
        var pictures = Channel.CreateUnbounded<CallAvatar.SpeechPosition?>();
        var running = call.Run((_, timing) => pictures.Writer.TryWrite(timing), () => { }, () => { }, ending.Token);

        try
        {
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            call.Speak(new byte[4_800], answer: 1);
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            await Placed(new([1], 0, Speaking: false), null);

            // Two seconds on it still has not said so. Its word is not waited for again.
            time.Advance(TimeSpan.FromSeconds(2));
            await Placed(new([2], 180_000, Speaking: false), null);
            call.Speak(new byte[4_800], answer: 2);
            (await avatar.Next(ending.Token)).Should().Be("clear");
            (await avatar.Next(ending.Token)).Should().Be("speak 3200");
            await Placed(new([3], 189_000, Speaking: false), new(2, 0));
            await Placed(new([4], 193_500, Speaking: false), new(2, 50));
        }
        finally
        {
            await ending.CancelAsync();
            await running;
        }

        async Task Placed(LiveAvatarFrame frame, CallAvatar.SpeechPosition? expected)
        {
            await avatar.Picture(frame, ending.Token);
            (await pictures.Reader.ReadAsync(ending.Token)).Should().Be(expected);
        }
    }

    #endregion

    #region Nested Types

    private sealed class RecordingAvatar : ILiveAvatar
    {
        #region Properties

        public Channel<byte[]> Speech { get; } = Channel.CreateUnbounded<byte[]>();

        public TaskCompletionSource Cleared { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Interface Implementations

        public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken) =>
            Speech.Writer.WriteAsync(pcm.ToArray(), cancellationToken).AsTask();

        public Task Interrupt(CancellationToken cancellationToken)
        {
            Cleared.TrySetResult();
            return Task.CompletedTask;
        }

        public async IAsyncEnumerable<LiveAvatarFrame> Video([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            yield break;
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    private sealed class ScriptedAvatar : ILiveAvatar
    {
        #region Private Fields

        private readonly Channel<string> happened = Channel.CreateUnbounded<string>();

        private readonly Channel<(LiveAvatarFrame Frame, TaskCompletionSource Shown)> pictures =
            Channel.CreateUnbounded<(LiveAvatarFrame, TaskCompletionSource)>();

        private TaskCompletionSource? clearing;

        #endregion

        #region Public Methods

        public Task<string> Next(CancellationToken cancellationToken) =>
            happened.Reader.ReadAsync(cancellationToken).AsTask();

        public void HoldClear() => clearing = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public void ReleaseClear() => clearing?.TrySetResult();

        public async Task Picture(LiveAvatarFrame frame, CancellationToken cancellationToken)
        {
            var shown = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            await pictures.Writer.WriteAsync((frame, shown), cancellationToken);
            await shown.Task.WaitAsync(cancellationToken);
        }

        #endregion

        #region Interface Implementations

        public Task Speak(ReadOnlyMemory<byte> pcm, CancellationToken cancellationToken) =>
            happened.Writer.WriteAsync($"speak {pcm.Length}", cancellationToken).AsTask();

        public async Task Interrupt(CancellationToken cancellationToken)
        {
            await happened.Writer.WriteAsync("clear", cancellationToken);
            if (clearing is { } blocked)
            {
                await blocked.Task.WaitAsync(cancellationToken);
            }
        }

        public async IAsyncEnumerable<LiveAvatarFrame> Video([EnumeratorCancellation] CancellationToken cancellationToken)
        {
            await foreach (var (frame, shown) in pictures.Reader.ReadAllAsync(cancellationToken))
            {
                yield return frame;
                shown.TrySetResult();
            }
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;

        #endregion
    }

    #endregion
}
