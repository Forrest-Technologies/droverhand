namespace Drover.Ui.Bots;

/// <summary>
/// The keys of a person's own keyboard as the sandbox names them. A key that types a character alone (a letter, a
/// digit, the space bar) is a key press only with Ctrl or Alt held; otherwise its character is typed as text.
/// </summary>
public static class SandboxKeyboard
{
    #region Private Fields

    private static readonly FrozenDictionary<string, string> named = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["Back"] = "backspace",
        ["Delete"] = "delete",
        ["Down"] = "down",
        ["End"] = "end",
        ["Enter"] = "enter",
        ["Escape"] = "escape",
        ["Home"] = "home",
        ["Insert"] = "insert",
        ["Left"] = "left",
        ["PageDown"] = "page_down",
        ["PageUp"] = "page_up",
        ["Right"] = "right",
        ["Up"] = "up",
    }.ToFrozenDictionary(StringComparer.Ordinal);

    #endregion

    #region Public Methods

    /// <summary>
    /// The keys to press in the sandbox for the key named <paramref name="key"/> (the platform's name for it: Enter,
    /// Back, PageUp, F5, A, Number4, Space) with these modifiers held, the modifiers first. Null when the key is not
    /// one the sandbox presses: Tab, which moves the focus here, and a character typed without Ctrl or Alt.
    /// </summary>
    public static IReadOnlyList<string>? Chord(string key, bool ctrl, bool alt, bool shift)
    {
        var pressed = named.GetValueOrDefault(key) ?? Function(key) ?? (ctrl || alt ? Character(key) : null);
        if (pressed is null)
        {
            return null;
        }

        List<string> chord = [];
        if (ctrl)
        {
            chord.Add("ctrl");
        }

        if (alt)
        {
            chord.Add("alt");
        }

        if (shift)
        {
            chord.Add("shift");
        }

        chord.Add(pressed);
        return chord;
    }

    #endregion

    #region Private Methods

    private static string? Function(string key) =>
        key.Length is 2 or 3 && key[0] is 'F' && int.TryParse(key.AsSpan(1), NumberStyles.None, CultureInfo.InvariantCulture, out var number) && number is >= 1 and <= 12
            ? $"f{number}"
            : null;

    private static string? Character(string key) => key switch
    {
        "Space" => "space",
        [>= 'A' and <= 'Z'] => key.ToLowerInvariant(),
        ['N', 'u', 'm', 'b', 'e', 'r', >= '0' and <= '9'] => key[^1..],
        _ => null,
    };

    #endregion
}
