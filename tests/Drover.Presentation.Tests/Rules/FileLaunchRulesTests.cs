namespace Drover.Presentation.Tests.Rules;

public sealed class FileLaunchRulesTests
{
    #region Public Methods

    [Theory]
    [InlineData("Chat/FileCard.cs")]
    [InlineData("Pages/Projects/ProjectPage.cs")]
    public void File_controls_do_not_hand_authenticated_addresses_to_the_device_launcher(string path)
    {
        var source = File.ReadAllText(Path.Combine(Repository.NativeFolder, path));

        source.Should().NotContain("Launcher.LaunchUriAsync");
    }

    #endregion
}
