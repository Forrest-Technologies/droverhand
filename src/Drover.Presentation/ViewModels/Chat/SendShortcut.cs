namespace Drover.Presentation.ViewModels.Chat;

/// <summary>The key gesture that sends text from a conversation composer.</summary>
public enum SendShortcut
{
    /// <summary>Enter sends, including the existing Control+Enter and Command+Enter gestures.</summary>
    Enter,

    /// <summary>Control+Enter or Command+Enter sends.</summary>
    ModifiedEnter,

    /// <summary>Only the visible Send button sends.</summary>
    ButtonOnly,
}


/// <summary>Decides whether an Enter key press sends the composer text.</summary>
public static class SendShortcuts
{
    #region Public Methods

    public static bool Sends(
        SendShortcut shortcut,
        bool coarsePointer,
        bool shift,
        bool control,
        bool command,
        bool alt)
    {
        if (coarsePointer || shift || alt)
        {
            return false;
        }

        return shortcut switch
        {
            SendShortcut.Enter => !(control && command),
            SendShortcut.ModifiedEnter => control != command,
            _ => false,
        };
    }

    #endregion
}
