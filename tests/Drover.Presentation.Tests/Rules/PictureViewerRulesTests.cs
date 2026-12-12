namespace Drover.Presentation.Tests.Rules;

public sealed class PictureViewerRulesTests
{
    #region Public Methods

    [Fact]
    public void Picture_viewer_supports_touch_pointer_and_keyboard_inspection()
    {
        var source = File.ReadAllText(Path.Combine(Repository.NativeFolder, "Chat", "PictureViewer.cs"));

        source.Should().Contain("ZoomMode = ZoomMode.Enabled", "pinch zoom belongs to the native viewer");
        source.Should().Contain("DoubleTapped", "a pointer or touch can quickly enter and leave inspection");
        source.Should().Contain("PreviewKeyDown", "keyboard users can zoom and pan the picture");
        source.Should().Contain("VirtualKey.Left");
        source.Should().Contain("VirtualKey.Right");
        source.Should().Contain("AutomationProperties.SetName(zoomIn, \"Zoom in\")");
        source.Should().Contain("AutomationProperties.SetName(zoomOut, \"Zoom out\")");
        source.Should().Contain("AutomationProperties.SetName(fit, \"Fit picture\")");
    }

    [Fact]
    public void Picture_viewer_has_a_reusable_loaded_picture_entry_point()
    {
        var source = File.ReadAllText(Path.Combine(Repository.NativeFolder, "Chat", "PictureViewer.cs"));

        source.Should().Contain("public void Open(");
        source.Should().Contain("Microsoft.UI.Xaml.Media.Imaging.WriteableBitmap source");
        source.Should().Contain("string name");
        source.Should().Contain("int width");
        source.Should().Contain("int height");
        source.Should().Contain("source?.PixelWidth", "missing metadata falls back to the decoded picture");
        source.Should().Contain("source?.PixelHeight", "missing metadata falls back to the decoded picture");
        source.Should().Contain("FlowPanel tools", "controls wrap instead of widening a narrow viewer");
        source.Should().Contain("Func<Task>? action", "save or download remains available in the viewer");
    }

    #endregion
}
