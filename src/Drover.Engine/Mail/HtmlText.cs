namespace Drover.Engine.Mail;

/// <summary>
/// The text of an HTML email body, with its markup taken out. It is not a browser and never runs anything: script and
/// style contents are dropped, block elements become line breaks, tags are removed, and the common and numeric
/// character references are decoded. The result is untrusted text like any other body.
/// </summary>
public static class HtmlText
{
    #region Private Fields

    /// <summary>The longest character reference read, which bounds the look at each ampersand.</summary>
    private const int MaxReferenceLength = 10;

    private static readonly string[] blocks =
    [
        "p", "div", "br", "li", "ul", "ol", "tr", "table", "blockquote", "pre", "hr",
        "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "header", "footer",
    ];

    #endregion

    #region Public Methods

    /// <summary>The visible text of <paramref name="html"/>, or null when it has none.</summary>
    public static string? ToText(string? html)
    {
        if (string.IsNullOrWhiteSpace(html))
        {
            return null;
        }

        var text = new StringBuilder(html.Length);
        var at = 0;

        while (at < html.Length)
        {
            var open = html.IndexOf('<', at);

            if (open < 0)
            {
                Decode(html.AsSpan(at), text);
                break;
            }

            Decode(html.AsSpan(at, open - at), text);
            var close = html.IndexOf('>', open);

            if (close < 0)
            {
                break;
            }

            var tag = html.AsSpan(open + 1, close - open - 1).Trim();
            var name = TagName(tag);

            if (name is "script" or "style" or "head")
            {
                var end = html.IndexOf($"</{name}", close, StringComparison.OrdinalIgnoreCase);
                at = end < 0 ? html.Length : html.IndexOf('>', end) + 1;
                if (at <= 0)
                {
                    break;
                }

                continue;
            }

            if (blocks.Contains(name))
            {
                NewLine(text);
            }

            at = close + 1;
        }

        var reduced = Collapse(text.ToString());
        return reduced.Length == 0 ? null : reduced;
    }

    #endregion

    #region Private Methods

    private static string TagName(ReadOnlySpan<char> tag)
    {
        var end = 0;

        while (end < tag.Length && (char.IsAsciiLetterOrDigit(tag[end]) || tag[end] is '-'))
        {
            end++;
        }

        return tag[..end].ToString().ToLowerInvariant();
    }

    /// <summary>Decodes the named and numeric references a body holds; anything else is left as written.</summary>
    private static void Decode(ReadOnlySpan<char> text, StringBuilder target)
    {
        for (var index = 0; index < text.Length; index++)
        {
            if (text[index] != '&' || !Reference(text[index..], out var decoded, out var length))
            {
                target.Append(text[index]);
                continue;
            }

            target.Append(decoded);
            index += length - 1;
        }
    }

    private static bool Reference(ReadOnlySpan<char> text, out string decoded, out int length)
    {
        decoded = string.Empty;
        length = 0;

        // The scan is bounded, so a body of ampersands costs one short look each rather than a walk to the end.
        var window = text[..Math.Min(text.Length, MaxReferenceLength + 2)];
        var end = window.IndexOf(';');

        if (end is < 3 or > MaxReferenceLength)
        {
            return false;
        }

        var name = window[1..end];

        if (name.StartsWith('#'))
        {
            var digits = name[1] is 'x' or 'X' ? name[2..] : name[1..];

            if (digits.Length == 0 || !TryNumber(name[1] is 'x' or 'X', digits, out var number)
                || number is <= 0 or > 0x10FFFF or (>= 0xD800 and <= 0xDFFF))
            {
                return false;
            }

            decoded = char.ConvertFromUtf32(number);
            length = end + 1;
            return true;
        }

        decoded = name.ToString() switch
        {
            "amp" => "&",
            "lt" => "<",
            "gt" => ">",
            "quot" => "\"",
            "apos" => "'",
            "nbsp" => " ",
            "mdash" => "\u2014",
            "ndash" => "\u2013",
            "hellip" => "\u2026",
            "rsquo" => "\u2019",
            "lsquo" => "\u2018",
            "ldquo" => "\u201C",
            "rdquo" => "\u201D",
            _ => string.Empty,
        };

        length = decoded.Length > 0 ? end + 1 : 0;
        return decoded.Length > 0;
    }

    private static bool TryNumber(bool hex, ReadOnlySpan<char> digits, out int number) =>
        hex
            ? int.TryParse(digits, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out number)
            : int.TryParse(digits, NumberStyles.Integer, CultureInfo.InvariantCulture, out number);

    private static void NewLine(StringBuilder text)
    {
        if (text.Length > 0 && text[^1] is not '\n')
        {
            text.Append('\n');
        }
    }

    /// <summary>Drops trailing spaces, keeps at most one empty line, and trims both ends.</summary>
    private static string Collapse(string text)
    {
        List<string> lines = [];
        var blank = false;

        foreach (var raw in text.Split('\n'))
        {
            var line = raw.TrimEnd();

            if (line.Length == 0)
            {
                if (lines.Count > 0)
                {
                    blank = true;
                }

                continue;
            }

            if (blank)
            {
                lines.Add(string.Empty);
                blank = false;
            }

            lines.Add(line);
        }

        return string.Join("\n", lines).Trim();
    }

    #endregion
}
