namespace Drover.Presentation.Tests.Components;

public sealed class PictureShelfTests
{
    #region Public Methods

    [Fact]
    public void A_kept_picture_is_found_again_and_one_never_kept_is_not()
    {
        var shelf = new PictureShelf<string>(maxPictures: 2, maxWeight: 100);

        shelf.Keep("one", "first", 10);

        shelf.Find("one").Should().Be("first");
        shelf.Find("two").Should().BeNull();
    }

    [Fact]
    public void Past_the_count_the_picture_used_longest_ago_goes()
    {
        var shelf = new PictureShelf<string>(maxPictures: 2, maxWeight: 100);
        shelf.Keep("one", "first", 10);
        shelf.Keep("two", "second", 10);
        shelf.Find("one").Should().NotBeNull("looking at a picture counts as using it");

        shelf.Keep("three", "third", 10);

        shelf.Find("two").Should().BeNull();
        shelf.Find("one").Should().Be("first");
        shelf.Find("three").Should().Be("third");
        shelf.Count.Should().Be(2);
    }

    [Fact]
    public void Past_the_weight_old_pictures_go_until_the_new_one_fits()
    {
        var shelf = new PictureShelf<string>(maxPictures: 10, maxWeight: 100);
        shelf.Keep("one", "first", 40);
        shelf.Keep("two", "second", 40);

        shelf.Keep("three", "third", 50);

        shelf.Find("one").Should().BeNull();
        shelf.Find("two").Should().Be("second");
        shelf.Weight.Should().Be(90);
    }

    [Fact]
    public void A_picture_heavier_than_the_shelf_is_not_kept_and_pushes_nothing_out()
    {
        var shelf = new PictureShelf<string>(maxPictures: 10, maxWeight: 100);
        shelf.Keep("one", "first", 40);

        shelf.Keep("huge", "too large", 101);

        shelf.Find("huge").Should().BeNull();
        shelf.Find("one").Should().Be("first");
    }

    [Fact]
    public void Keeping_a_picture_again_replaces_it_without_counting_it_twice()
    {
        var shelf = new PictureShelf<string>(maxPictures: 10, maxWeight: 100);
        shelf.Keep("one", "first", 40);

        shelf.Keep("one", "again", 30);

        shelf.Find("one").Should().Be("again");
        shelf.Count.Should().Be(1);
        shelf.Weight.Should().Be(30);
    }

    #endregion
}
