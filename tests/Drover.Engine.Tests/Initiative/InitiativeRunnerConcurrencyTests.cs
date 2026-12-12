namespace Drover.Engine.Tests.Initiative;

public sealed class InitiativeRunnerConcurrencyTests
{
    #region Public Methods

    [Fact]
    public async Task Due_people_are_checked_concurrently_with_a_strict_bound()
    {
        const int MaxConcurrency = 3;
        var enteredBound = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var concurrent = 0;
        var mostConcurrent = 0;
        var entries = Enumerable.Range(0, 20).ToList();
        var running = InitiativeRunner.RunChecks(
            entries,
            MaxConcurrency,
            async (entry, cancellationToken) =>
            {
                var nowConcurrent = Interlocked.Increment(ref concurrent);
                SetMax(ref mostConcurrent, nowConcurrent);

                if (nowConcurrent == MaxConcurrency)
                {
                    enteredBound.TrySetResult();
                }

                await release.Task.WaitAsync(cancellationToken);
                Interlocked.Decrement(ref concurrent);
                return entry % 2 == 0;
            },
            TestContext.Current.CancellationToken);

        await enteredBound.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        concurrent.Should().Be(MaxConcurrency);
        running.IsCompleted.Should().BeFalse();
        release.SetResult();

        (await running).Should().Be(10);
        mostConcurrent.Should().Be(MaxConcurrency);
        concurrent.Should().Be(0);
    }

    [Fact]
    public async Task Cancelling_checks_stops_all_waiting_work()
    {
        using var stopping = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var entries = Enumerable.Range(0, 20).ToList();
        var running = InitiativeRunner.RunChecks(
            entries,
            2,
            async (_, cancellationToken) =>
            {
                entered.TrySetResult();
                await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
                return false;
            },
            stopping.Token);

        await entered.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        await stopping.CancelAsync();

        await FluentActions.Awaiting(() => running).Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion

    #region Concurrency Tracking

    private static void SetMax(ref int target, int candidate)
    {
        var current = Volatile.Read(ref target);

        while (candidate > current)
        {
            var found = Interlocked.CompareExchange(ref target, candidate, current);

            if (found == current)
            {
                return;
            }

            current = found;
        }
    }

    #endregion
}
