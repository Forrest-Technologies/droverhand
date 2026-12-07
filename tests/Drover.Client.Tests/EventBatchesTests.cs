namespace Drover.Client.Tests;

/// <summary>
/// Events that arrive together reach the screen as one change, in order and none dropped, so a run picked up again
/// lands where it is now instead of replaying step by step.
/// </summary>
public sealed class EventBatchesTests
{
    #region Public Methods

    [Fact]
    public async Task A_burst_arrives_as_one_batch_in_order()
    {
        var batches = await Collect(Burst(1, 2, 3, 4, 5));

        batches.Should().ContainSingle().Which.Should().Equal(1, 2, 3, 4, 5);
    }

    [Fact]
    public async Task Items_that_come_apart_are_not_joined()
    {
        var batches = await Collect(Spaced(1, 2));

        batches.Should().HaveCount(2);
        batches.SelectMany(batch => batch).Should().Equal(1, 2);
    }

    [Fact]
    public async Task A_failure_comes_after_the_items_that_came_before_it()
    {
        var seen = new List<int>();
        var read = async () =>
        {
            await foreach (var batch in Failing().Batched(TimeSpan.FromMilliseconds(20)))
            {
                seen.AddRange(batch);
            }
        };

        await read.Should().ThrowAsync<InvalidOperationException>();
        seen.Should().Equal(1, 2);
    }

    #endregion

    #region Private Methods

    private static async Task<List<IReadOnlyList<int>>> Collect(IAsyncEnumerable<int> source)
    {
        List<IReadOnlyList<int>> batches = [];
        await foreach (var batch in source.Batched(TimeSpan.FromMilliseconds(40)))
        {
            batches.Add(batch);
        }

        return batches;
    }

    private static async IAsyncEnumerable<int> Burst(params int[] items)
    {
        foreach (var item in items)
        {
            yield return item;
        }

        await Task.CompletedTask;
    }

    private static async IAsyncEnumerable<int> Spaced(params int[] items)
    {
        foreach (var item in items)
        {
            yield return item;
            await Task.Delay(300);
        }
    }

    private static async IAsyncEnumerable<int> Failing()
    {
        yield return 1;
        yield return 2;
        await Task.Delay(1);
        throw new InvalidOperationException("The stream broke.");
    }

    #endregion
}
