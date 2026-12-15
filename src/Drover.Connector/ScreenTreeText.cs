namespace Drover.Connector;

/// <summary>
/// A window's tree as lines, for a queue step that watches for text or names its element by text. An element's id is
/// where the computer writes it: in brackets at the start of a desktop line, at the end of a phone's.
/// </summary>
public sealed partial class ScreenTreeText
{
    #region Private Fields

    private readonly List<(string Words, string? Element)> lines = [];

    #endregion

    #region Public Methods

    public static ScreenTreeText Read(string? tree)
    {
        var read = new ScreenTreeText();

        foreach (var raw in (tree ?? string.Empty).Split('\n'))
        {
            var line = raw.Trim();

            if (line.Length == 0 || line == ScreenJobs.TreeCutLine)
            {
                continue;
            }

            var id = DesktopId().Match(line) is { Success: true } desktop ? desktop : PhoneId().Match(line);
            read.lines.Add(id.Success ? (line.Remove(id.Index, id.Length).Trim(), id.Groups[1].Value) : (line, null));
        }

        return read;
    }

    /// <summary>True when any line holds the text, whatever its case.</summary>
    public bool Shows(string text) =>
        lines.Any(line => line.Words.Contains(text, StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// The one element whose line holds the text. With several, the one that holds it as whole words, and of those
    /// the one whose quoted name is exactly it. <c>Many</c> when that still leaves more than one: the computer does
    /// not guess between them.
    /// </summary>
    public (string? Element, bool Many) Element(string text)
    {
        List<(string Words, string Element)> fits =
        [
            .. lines.Where(line => line.Element is not null && line.Words.Contains(text, StringComparison.OrdinalIgnoreCase))
                .Select(line => (line.Words, line.Element!)),
        ];

        if (fits.Count > 1 && fits.Where(fit => WholeWords(fit.Words, text)).ToList() is { Count: > 0 } whole)
        {
            fits = whole;
        }

        if (fits.Count > 1 && fits.Where(fit => fit.Words.Contains($"\"{text}\"", StringComparison.OrdinalIgnoreCase)).ToList() is { Count: > 0 } named)
        {
            fits = named;
        }

        return fits.Count switch
        {
            0 => (null, false),
            1 => (fits[0].Element, false),
            _ => (null, true),
        };
    }

    #endregion

    #region Private Methods

    private static bool WholeWords(string words, string text)
    {
        for (var at = words.IndexOf(text, StringComparison.OrdinalIgnoreCase);
            at >= 0;
            at = words.IndexOf(text, at + 1, StringComparison.OrdinalIgnoreCase))
        {
            var before = at == 0 || !char.IsLetterOrDigit(words[at - 1]);
            var after = at + text.Length >= words.Length || !char.IsLetterOrDigit(words[at + text.Length]);

            if (before && after)
            {
                return true;
            }
        }

        return false;
    }

    [GeneratedRegex(@"^(?:-\s*)?\[([0-9]{1,6})\]", RegexOptions.CultureInvariant)]
    private static partial Regex DesktopId();

    [GeneratedRegex(@"\[(e[0-9]{1,6})\](?:\s+at\s+[0-9]{1,5},[0-9]{1,5})?$", RegexOptions.CultureInvariant)]
    private static partial Regex PhoneId();

    #endregion
}
