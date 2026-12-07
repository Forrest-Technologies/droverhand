namespace Drover.Adapters.Conformance.Voice;

/// <summary>A provider session takes bot speech and interruption commands, then yields client-ready JPEG frames.</summary>
public abstract class LiveAvatarConformance
{
    #region Public Methods

    [Fact]
    public async Task Drives_a_live_face_and_interrupts_its_speech()
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(15));
        var token = timeout.Token;
        var subject = await Start(token);
        await using var wire = subject.Wire;
        await using var avatar = subject.Avatar;
        byte[] pcm = [0, 0, 42, 0, 84, 0, 0, 0];
        await avatar.Speak(pcm, token);
        (await subject.Speech(token)).Should().Equal(pcm);
        await avatar.Interrupt(token);
        await subject.Interrupted(token);

        await using var frames = avatar.Video(token).GetAsyncEnumerator(token);
        var reading = frames.MoveNextAsync().AsTask();
        await Task.WhenAll(reading, subject.ProduceFrame(token));
        (await reading).Should().BeTrue();
        frames.Current.Jpeg.Take(3).Should().Equal(255, 216, 255);
    }

    #endregion

    #region Adapter Hooks

    protected abstract Task<LiveAvatarUnderTest> Start(CancellationToken cancellationToken);

    #endregion

    #region Nested Types

    protected sealed record LiveAvatarUnderTest(
        ILiveAvatar Avatar,
        IAsyncDisposable Wire,
        Func<CancellationToken, Task<byte[]>> Speech,
        Func<CancellationToken, Task> Interrupted,
        Func<CancellationToken, Task> ProduceFrame);

    #endregion
}
