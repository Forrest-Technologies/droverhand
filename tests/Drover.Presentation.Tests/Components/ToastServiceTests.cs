namespace Drover.Presentation.Tests.Components;

/// <summary>Toast lifetime, repeat feedback and actions, with time controlled by the test.</summary>
public sealed class ToastServiceTests
{
    #region Private Fields

    private static readonly TimeSpan lifetime = TimeSpan.FromSeconds(6);

    private readonly FakeTimeProvider time = new();

    #endregion

    #region Public Methods

    [Theory]
    [InlineData(ToastKind.Info)]
    [InlineData(ToastKind.Success)]
    [InlineData(ToastKind.Warning)]
    [InlineData(ToastKind.Error)]
    public async Task Feedback_clears_without_a_dismissal(ToastKind kind)
    {
        var service = new ToastService(time);
        var cleared = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        service.Changed += () =>
        {
            if (service.Toasts.Count == 0)
            {
                cleared.TrySetResult();
            }
        };

        service.Show("Sample feedback.", kind);
        service.Toasts.Should().ContainSingle();
        time.Advance(lifetime);
        await cleared.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
    }

    [Fact]
    public async Task Repeating_feedback_reuses_its_id_and_restarts_its_time()
    {
        var service = new ToastService(time);
        var cleared = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        service.Changed += () =>
        {
            if (service.Toasts.Count == 0)
            {
                cleared.TrySetResult();
            }
        };

        service.Show("Sample error.", ToastKind.Error);
        var first = service.Toasts.Single();
        time.Advance(lifetime / 2);
        service.Show("Sample error.", ToastKind.Error);

        service.Toasts.Should().ContainSingle().Which.Id.Should().Be(first.Id);
        time.Advance(lifetime / 2);
        service.Toasts.Should().ContainSingle();
        time.Advance(lifetime / 2);
        await cleared.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
    }

    [Fact]
    public async Task Recent_feedback_does_not_evict_an_action_and_the_action_runs_once()
    {
        var service = new ToastService(time);
        using var host = new ToastHostViewModel(service);
        var presses = 0;
        var action = new ToastAction("Undo", () =>
        {
            presses++;
            return Task.CompletedTask;
        });

        service.Show("Sample removal.", ToastKind.Success, action);
        service.Show("Sample removal.", ToastKind.Success, action);
        for (var index = 0; index < 5; index++)
        {
            service.Show($"Sample error {index}.", ToastKind.Error);
        }

        service.Toasts.Where(toast => toast.Action is not null).Should().HaveCount(2);
        service.Toasts.Where(toast => toast.Action is null).Select(toast => toast.Message)
            .Should().Equal("Sample error 2.", "Sample error 3.", "Sample error 4.");

        var first = service.Toasts[0];
        await host.Act(first);
        await host.Act(first);
        presses.Should().Be(1);
        service.Toasts.Should().ContainSingle(toast => toast.Action != null);
    }

    #endregion
}
