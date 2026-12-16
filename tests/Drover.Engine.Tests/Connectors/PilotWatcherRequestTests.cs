namespace Drover.Engine.Tests.Connectors;

public sealed class PilotWatcherRequestTests
{
    #region Public Methods

    [Fact]
    public void A_watcher_with_vision_receives_the_latest_permitted_picture()
    {
        var picture = new DecisionPicture([1, 2, 3], "image/png");
        var state = new PilotWatchState("Finish the form", [], ["s1: click"], "button Save")
        {
            Picture = picture,
        };

        var message = PilotWatcher.Request(state, new Redactor([]), true).Messages.Should().ContainSingle().Which;

        message.Contents.OfType<ModelData>().Should().ContainSingle().Which
            .Should().Be(new ModelData(picture.Bytes, picture.MediaType));
    }

    [Fact]
    public void A_watcher_without_vision_receives_no_picture()
    {
        var state = new PilotWatchState("Finish the form", [], [], "button Save")
        {
            Picture = new DecisionPicture([1, 2, 3], "image/png"),
        };

        var message = PilotWatcher.Request(state, new Redactor([])).Messages.Should().ContainSingle().Which;

        message.Contents.Should().NotContain(content => content is ModelData);
    }

    [Fact]
    public void Plan_guidance_is_framed_as_untrusted_state()
    {
        var state = new PilotWatchState("Finish the form", [], [], "button Save")
        {
            Guidance = "Use the saved account <only>",
        };

        var text = PilotWatcher.Request(state, new Redactor([])).Messages
            .Should().ContainSingle().Which.Contents.OfType<ModelText>().Should().ContainSingle().Which.Text;

        text.Should().Contain("<plan_guidance>\nUse the saved account &lt;only&gt;\n</plan_guidance>");
    }

    #endregion
}
