namespace Drover.Server.Tests;

public sealed class ScheduleLoopTests
{
    #region Public Methods

    [Fact]
    public async Task Scheduled_work_keeps_running_while_an_initiative_pass_is_blocked()
    {
        using var stopping = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        var time = new FakeTimeProvider();
        var scheduleCalls = 0;
        var firstSchedule = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var secondSchedule = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var initiativeEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var initiativeCalls = 0;
        var running = ScheduleLoop.RunPasses(
            _ =>
            {
                if (Interlocked.Increment(ref scheduleCalls) == 1)
                {
                    firstSchedule.SetResult();
                }
                else
                {
                    secondSchedule.TrySetResult();
                }

                return Task.CompletedTask;
            },
            async cancellationToken =>
            {
                Interlocked.Increment(ref initiativeCalls);
                initiativeEntered.SetResult();
                await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            },
            time,
            stopping.Token);

        await Task.WhenAll(firstSchedule.Task, initiativeEntered.Task)
            .WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        time.Advance(ScheduleRunner.Interval);
        await secondSchedule.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        scheduleCalls.Should().Be(2);
        initiativeCalls.Should().Be(1, "one initiative pass cannot overlap itself");

        await stopping.CancelAsync();
        await FluentActions.Awaiting(() => running).Should().ThrowAsync<OperationCanceledException>();
    }

    [Fact]
    public async Task A_pass_never_overlaps_itself_when_more_ticks_arrive_while_it_is_working()
    {
        using var stopping = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        var time = new FakeTimeProvider();
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var secondEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var concurrent = 0;
        var calls = 0;
        var running = ScheduleLoop.RunPasses(
            async cancellationToken =>
            {
                Interlocked.Increment(ref concurrent);
                var call = Interlocked.Increment(ref calls);

                if (call == 1)
                {
                    entered.SetResult();
                    await release.Task.WaitAsync(cancellationToken);
                }
                Interlocked.Decrement(ref concurrent);

                if (call > 1)
                {
                    secondEntered.TrySetResult();
                }
            },
            _ => Task.CompletedTask,
            time,
            stopping.Token);

        await entered.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        time.Advance(ScheduleRunner.Interval + ScheduleRunner.Interval);
        calls.Should().Be(1);
        release.SetResult();
        await secondEntered.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        concurrent.Should().Be(0);

        await stopping.CancelAsync();
        await FluentActions.Awaiting(() => running).Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion
}
