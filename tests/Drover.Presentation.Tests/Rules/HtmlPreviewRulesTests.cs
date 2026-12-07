namespace Drover.Presentation.Tests.Rules;

/// <summary>The browser containment boundary for untrusted bot HTML.</summary>
public sealed class HtmlPreviewRulesTests
{
    #region Public Methods

    [Fact]
    public void The_browser_preview_is_an_empty_capability_iframe()
    {
        var source = NativeSource("Chat", "HtmlPreview.cs");

        source.Should().Contain("CreateHtmlElement(\"iframe\")");
        source.Should().Contain("(\"sandbox\", string.Empty)");
        source.Should().Contain("(\"credentialless\", string.Empty)");
        source.Should().Contain("(\"referrerpolicy\", \"no-referrer\")");
        source.Should().Contain("(\"allow\", string.Empty)");
        source.Should().NotContain("allow-same-origin");
        source.Should().NotContain("allow-scripts");
        source.Should().NotContain("allow-forms");
        source.Should().NotContain("allow-popups");
        source.Should().NotContain("allow-top-navigation");
        source.Should().NotContain("allow-downloads");
        source.Should().NotContain("SetHtmlContent");
    }

    [Fact]
    public void Only_the_browser_head_offers_or_requests_contained_html_preview()
    {
        var source = NativeSource("Chat", "FileCard.cs");

        source.Should().Contain("openPreview.Visibility = OperatingSystem.IsBrowser() && model.CanPreview");
        source.Should().MatchRegex(
            @"if \(OperatingSystem\.IsBrowser\(\)\)\s*\{\s*openPreview\.Click \+= async \(_, _\) => await model\.Preview\(\);\s*\}");
    }

    #endregion

    #region Private Methods

    private static string NativeSource(params string[] path) =>
        File.ReadAllText(Path.Combine([Repository.NativeFolder, .. path]));

    #endregion
}
