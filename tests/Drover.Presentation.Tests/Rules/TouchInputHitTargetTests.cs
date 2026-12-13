namespace Drover.Presentation.Tests.Rules;

/// <summary>
/// Proves that touch-first input hit targets stay reachable: composer actions do not steal focus on a coarse pointer,
/// the facet paint surface does not eat hits, the browser soft keyboard can receive a real tap on semantic fields, and
/// the iOS shell keeps the composer above the keyboard.
/// </summary>
public sealed class TouchInputHitTargetTests
{
    #region Public Methods

    [Fact]
    public void Composer_actions_beside_the_field_refuse_focus_on_a_coarse_pointer()
    {
        var composer = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/Composer.cs").Text;

        composer.Should().Contain("Targets.IsCoarse");
        composer.Should().Contain("send.AllowFocusOnInteraction = false");
        composer.Should().Contain("stop.AllowFocusOnInteraction = false");
        composer.Should().Contain("more.AllowFocusOnInteraction = false");
        composer.Should().Contain("discard.AllowFocusOnInteraction = false");
        composer.Should().Contain("removeQuote.AllowFocusOnInteraction = false");
        composer.Should().NotContain("OperatingSystem.IsAndroid()", "Send must keep its place under the finger on iOS too");
    }

    [Fact]
    public void Conversation_search_clear_refuses_focus_on_a_coarse_pointer()
    {
        var search = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/ConversationSearch.cs").Text;

        search.Should().Contain("Targets.IsCoarse");
        search.Should().Contain("clear.AllowFocusOnInteraction = false");
    }

    [Fact]
    public void Message_list_and_pane_use_the_phone_inset_on_a_narrow_width()
    {
        var list = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/MessageList.cs").Text;
        var pane = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/ConversationPane.cs").Text;

        list.Should().Contain("FitInsets");
        list.Should().Contain("DvBreakPhone");
        list.Should().Contain("DvSpace2");
        pane.Should().Contain("FitInsets");
        pane.Should().Contain("DvBreakPhone");
        pane.Should().Contain("DvSpace2");
    }

    [Fact]
    public void Facet_paint_surface_is_not_hit_test_visible()
    {
        var facet = Repository.NativeFiles(".cs").Single(file => file.Path == "Controls/Facet.cs").Text;

        facet.Should().Contain("IsHitTestVisible = false");
        facet.Should().Contain("private sealed class Surface");
    }

    [Fact]
    public void Browser_accessibility_adapter_gives_semantic_text_fields_pointer_events()
    {
        var nativeRoot = Path.Combine(Repository.Root, "src", "Drover.Native");
        var adapter = File.ReadAllText(Path.Combine(nativeRoot, "Platforms", "WebAssembly", "WasmScripts", "Accessibility.js"));

        adapter.Should().Contain("#uno-semantics-root input, #uno-semantics-root textarea");
        adapter.Should().Contain("pointer-events: auto !important");
        adapter.Should().Contain("semanticPointer");
    }

    [Fact]
    public void Ios_safe_area_can_avoid_the_soft_keyboard_like_android()
    {
        var ios = Repository.NativeFiles(".cs").Single(file => file.Path == "Platforms/iOS/SafeArea.cs").Text;
        var shell = Repository.NativeFiles(".cs").Single(file => file.Path == "Shell/ShellView.cs").Text;

        ios.Should().Contain("bool avoidKeyboard = false");
        ios.Should().Contain("InputPane.GetForCurrentView()");
        ios.Should().Contain("OccludedRect.Height");
        shell.Should().Contain("SafeArea.Attach(this, avoidKeyboard: true)");
        shell.Should().Contain("ANDROID || __IOS__");
    }

    #endregion
}
