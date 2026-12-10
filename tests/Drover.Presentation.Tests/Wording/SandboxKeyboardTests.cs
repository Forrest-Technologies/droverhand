namespace Drover.Presentation.Tests.Wording;

public sealed class SandboxKeyboardTests
{
    [Theory]
    [InlineData("Enter", false, false, false, "enter")]
    [InlineData("Back", false, false, false, "backspace")]
    [InlineData("PageDown", false, false, false, "page_down")]
    [InlineData("F5", false, false, false, "f5")]
    [InlineData("F12", false, false, true, "shift f12")]
    [InlineData("Home", false, false, true, "shift home")]
    [InlineData("C", true, false, false, "ctrl c")]
    [InlineData("Number4", false, true, false, "alt 4")]
    [InlineData("Space", true, false, false, "ctrl space")]
    [InlineData("Delete", true, true, false, "ctrl alt delete")]
    public void A_key_of_the_keyboard_is_pressed_in_the_sandbox_under_its_name_there(
        string key, bool ctrl, bool alt, bool shift, string pressed) =>
        SandboxKeyboard.Chord(key, ctrl, alt, shift).Should().Equal(pressed.Split(' '));

    [Theory]
    [InlineData("Tab", false, false, false)]
    [InlineData("A", false, false, false)]
    [InlineData("A", false, false, true)]
    [InlineData("Number1", false, false, false)]
    [InlineData("Space", false, false, false)]
    [InlineData("F13", false, false, false)]
    [InlineData("Shift", false, false, true)]
    public void Tab_and_a_character_typed_alone_are_not_key_presses(string key, bool ctrl, bool alt, bool shift) =>
        SandboxKeyboard.Chord(key, ctrl, alt, shift).Should().BeNull();
}
