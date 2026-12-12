namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class SendShortcutTests
{
    #region Public Methods

    [Theory]
    [InlineData(SendShortcut.Enter, false, false, false, false, false, true)]
    [InlineData(SendShortcut.Enter, false, true, false, false, false, false)]
    [InlineData(SendShortcut.Enter, false, false, true, false, false, true)]
    [InlineData(SendShortcut.Enter, false, false, false, true, false, true)]
    [InlineData(SendShortcut.Enter, false, false, false, false, true, false)]
    [InlineData(SendShortcut.ModifiedEnter, false, false, true, false, false, true)]
    [InlineData(SendShortcut.ModifiedEnter, false, false, false, true, false, true)]
    [InlineData(SendShortcut.ModifiedEnter, false, false, true, true, false, false)]
    [InlineData(SendShortcut.ModifiedEnter, false, true, true, false, false, false)]
    [InlineData(SendShortcut.ModifiedEnter, false, false, true, false, true, false)]
    [InlineData(SendShortcut.ButtonOnly, false, false, false, false, false, false)]
    [InlineData(SendShortcut.ButtonOnly, false, false, true, false, false, false)]
    [InlineData(SendShortcut.Enter, true, false, false, false, false, false)]
    [InlineData(SendShortcut.ModifiedEnter, true, false, true, false, false, false)]
    public void Only_the_chosen_unambiguous_desktop_gesture_sends(
        SendShortcut shortcut,
        bool coarsePointer,
        bool shift,
        bool control,
        bool command,
        bool alt,
        bool expected)
    {
        SendShortcuts.Sends(shortcut, coarsePointer, shift, control, command, alt).Should().Be(expected);
    }

    #endregion
}
