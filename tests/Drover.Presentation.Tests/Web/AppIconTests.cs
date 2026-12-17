namespace Drover.Presentation.Tests.Web;

public sealed class AppIconTests
{
    [Theory]
    [InlineData("src/Drover.Native/Platforms/WebAssembly/wwwroot/manifest.webmanifest", "")]
    [InlineData("src/Drover.Server/Clients/retired-native-manifest.webmanifest", "/")]
    public void New_and_migrated_installs_use_the_platform_icons(string file, string prefix)
    {
        using var kit = JsonDocument.Parse(File.ReadAllText(Path.Combine(Repository.WebIcons, "site.webmanifest")));
        using var app = JsonDocument.Parse(File.ReadAllText(Path.Combine(Repository.Root, file)));

        var expected = kit.RootElement.GetProperty("icons").EnumerateArray().Select(icon =>
            (Source: $"{prefix}{icon.GetProperty("src").GetString()}",
                Size: icon.GetProperty("sizes").GetString(), Purpose: icon.GetProperty("purpose").GetString()));
        var actual = app.RootElement.GetProperty("icons").EnumerateArray().Select(icon =>
            (Source: icon.GetProperty("src").GetString(), Size: icon.GetProperty("sizes").GetString(),
                Purpose: icon.GetProperty("purpose").GetString()));

        actual.Should().BeEquivalentTo(expected);
    }
}
