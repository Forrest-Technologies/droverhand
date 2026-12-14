namespace Drover.Presentation.Tests.ViewModels;

/// <summary>A provider's model list can be searched and paged without losing the model being edited.</summary>
public sealed class ModelCatalogWindowTests
{
    #region Public Methods

    [Fact]
    public void A_short_last_page_does_not_repeat_models_from_the_page_before_it()
    {
        var entries = Entries(23);
        var window = new ModelCatalogWindow();

        window.Show(entries);
        window.HasSearch.Should().BeTrue();
        window.Previous().Should().BeFalse();
        window.Shown.Should().Equal(entries.Take(10));
        window.Next().Should().BeTrue();
        window.Shown.Should().Equal(entries.Skip(10).Take(10));
        window.Next().Should().BeTrue();
        window.Range.Should().Be("21–23 of 23");
        window.Shown.Should().Equal(entries.Skip(20));
        window.Next().Should().BeFalse();
        window.Previous().Should().BeTrue();
        window.Shown.Should().Equal(entries.Skip(10).Take(10));
    }

    [Fact]
    public void Both_name_and_identifier_can_find_a_model_and_a_new_search_starts_at_the_first_match()
    {
        var entries = Entries(24);
        var window = new ModelCatalogWindow();
        window.Show(entries);
        window.Next();

        window.Find(" SAMPLE 0 ");
        window.Shown.Should().Equal(entries.Take(10));
        window.HasPrevious.Should().BeFalse();
        window.Find("PROVIDER/023");
        window.Shown.Should().Equal(entries[22]);
        window.HasNext.Should().BeFalse();
        window.Find("no such model");
        window.Shown.Should().BeEmpty();
        window.Range.Should().BeEmpty();
        window.HasSearch.Should().BeTrue();
        window.Find(string.Empty);
        window.Shown.Should().Equal(entries.Take(10));
    }

    [Fact]
    public void An_updated_catalog_keeps_the_filter_and_the_current_page()
    {
        var entries = Entries(14);
        var window = new ModelCatalogWindow();
        window.Show(entries);
        window.Find("Sample");
        window.Next();

        entries[11] = entries[11] with { State = "missing" };
        window.Show([.. entries, entries[0] with { DisplayName = "Other", Model = "other" }]);

        window.Range.Should().Be("11–14 of 14");
        window.Shown.Should().Equal(entries.Skip(10));
        window.Shown[1].State.Should().Be("missing");
    }

    #endregion

    #region Private Methods

    private static ModelCatalogResponse[] Entries(int count) =>
        [.. Enumerable.Range(1, count).Select(index => new ModelCatalogResponse(
            $"provider/{index:D3}", $"Sample {index:D3}",
            new(null, null, true, true, false, false, [], false, false),
            new(null, null, null, "USD"), null, [], "available", DateTimeOffset.UnixEpoch))];

    #endregion
}
