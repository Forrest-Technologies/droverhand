namespace Drover.Domain.Tests;

public sealed class DecisionPictureTests
{
    #region Printing

    [Fact]
    public void A_picture_prints_only_its_size()
    {
        byte[] bytes = [0x89, 0x50, 0x4E, 0x47, 1, 2, 3];
        var picture = new DecisionPicture(bytes, "image/png");
        var request = new DecisionRequest(new Dictionary<string, string>(), []) { Pictures = new Dictionary<string, DecisionPicture> { ["screen"] = picture } };

        picture.ToString().Should().Be("a picture of 7 bytes");
        request.ToString().Should().NotContain(Convert.ToBase64String(bytes)).And.NotContain("137, 80");
    }

    [Fact]
    public void A_request_has_no_pictures_and_a_question_does_not_locate_unless_told()
    {
        new DecisionRequest(new Dictionary<string, string>(), []).Pictures.Should().BeEmpty();
        new DecisionQuestion("q", "Is it?").Locate.Should().BeFalse();
        new DecisionResult().Box.Should().BeNull();
    }

    #endregion
}
