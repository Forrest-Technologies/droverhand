namespace Drover.Companion.Phone;

/// <summary>What one key of the fixed list does on a phone.</summary>
public enum PhoneKey
{
    Back,
    Home,
    Recents,
    Enter,
    Backspace,
    PageUp,
    PageDown,
}


/// <summary>
/// The few keys a phone has, by the names of the fixed list every screen takes (<see cref="ScreenKeys"/>). A phone
/// presses one key at a time, so it has no combinations to refuse.
/// </summary>
public static class PhoneKeys
{
    #region Constants

    public const string NoSuchKeySentence =
        "A phone has no key like that. It takes one key at a time: enter, backspace, escape for Back, super for Home, menu for the recent apps, page_up and page_down.";

    #endregion

    #region Public Methods

    /// <summary>The key the names stand for, or null when a phone has none: any other key, and any two together.</summary>
    public static PhoneKey? Read(IReadOnlyList<string> keys) =>
        keys is [var key]
            ? key switch
            {
                "escape" or "esc" => PhoneKey.Back,
                "super" => PhoneKey.Home,
                "menu" => PhoneKey.Recents,
                "enter" => PhoneKey.Enter,
                "backspace" => PhoneKey.Backspace,
                "page_up" => PhoneKey.PageUp,
                "page_down" => PhoneKey.PageDown,
                _ => null,
            }
            : null;

    #endregion
}
