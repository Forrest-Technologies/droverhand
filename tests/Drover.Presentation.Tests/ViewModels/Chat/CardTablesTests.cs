namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class CardTablesTests
{
    #region Public Methods

    [Fact]
    public void Sorting_goes_up_then_down_then_back_to_the_bots_order()
    {
        var rows = Enumerable.Range(1, 1000).Reverse().Select(index => new[] { index.ToString(CultureInfo.InvariantCulture) }).ToArray();
        var table = new TableSpec(["Number"], rows) { Title = "Sample totals", Fallback = "Sample totals" };

        CardTables.Sorted(table, 0, CardSort.Ascending).Select(row => row[0]).Should().HaveCount(1000).And.StartWith("1", "2");
        CardTables.Sorted(table, 0, CardSort.Descending).Select(row => row[0]).Should().StartWith("1000", "999");
        CardTables.Sorted(table, 0, CardSort.Original).Should().BeSameAs(rows);
    }

    [Fact]
    public void Numbers_are_compared_as_numbers_not_as_text()
    {
        var table = new TableSpec(["Total"], [["10"], ["9"], ["100"]]) { Title = "Sample", Fallback = "Sample" };

        CardTables.Sorted(table, 0, CardSort.Ascending).Select(row => row[0]).Should().Equal("9", "10", "100");
    }

    #endregion
}
