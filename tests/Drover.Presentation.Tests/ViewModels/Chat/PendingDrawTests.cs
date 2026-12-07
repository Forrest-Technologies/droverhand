namespace Drover.Presentation.Tests.ViewModels.Chat;

/// <summary>Changes that come faster than the screen draws are drawn together, never queued one drawing each.</summary>
public sealed class PendingDrawTests : IDisposable
{
    #region Private Fields

    private readonly UiLoop ui = new();

    #endregion

    #region Public Methods

    public void Dispose() => ui.Dispose();

    [Fact]
    public async Task Changes_while_a_drawing_waits_are_drawn_by_it()
    {
        var drawn = 0;
        var draws = new PendingDraw(ui, () => drawn++);
        using var held = new ManualResetEventSlim();
        var busy = ui.Run(held.Wait);

        for (var change = 0; change < 50; change++)
        {
            draws.Request();
        }

        held.Set();
        await busy;
        await ui.Until(() => drawn.Should().Be(1));
    }

    [Fact]
    public async Task A_change_after_a_drawing_started_is_drawn_again()
    {
        var drawn = 0;
        PendingDraw? draws = null;
        draws = new PendingDraw(ui, () =>
        {
            if (++drawn == 1)
            {
                draws!.Request();
            }
        });

        draws.Request();

        await ui.Until(() => drawn.Should().Be(2, "the drawing that ran had already started when the change came"));
    }

    #endregion
}
